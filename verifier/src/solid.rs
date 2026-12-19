//! Elastic calculation for the `accurate` mode: blocks of equal size that shrink when they cool.
//!
//! Each block has 8 nodes. Extra bending modes (Wilson, Taylor) keep thin parts from being too stiff. The blocks come in groups, as
//! the print does: new blocks have no stress, and new nodes have no movement. Each block keeps its forces, so that a change
//! of stiffness, temperature or bond later gives the correct balance. The plate is a spring below each bottom node, which breaks at a limit.
//!
//! Not in the model: stress that goes away with time (creep), and plastic that stays bent after too much stress.

const NODES: usize = 8;
const DOF: usize = 3 * NODES;
/// Springs that hold loose plastic, as a part of the stiffness of one block.
const WEAK: f64 = 1e-11;
/// The solution is sufficiently exact when the remaining force is less than this part of the first.
const EXACT: f64 = 1e-6;
const MOST_STEPS: usize = 20_000;
/// A bond can break this many times before the result is taken as it is.
const MOST_BREAKS: usize = 60;

/// Stiffness and shrinkage load of one block with a modulus of 1 MPa.
struct Element {
    k: [[f64; DOF]; DOF],
    /// Force for a strain of 1 in all directions.
    load: [f64; DOF],
}

/// Change `a` (n × n) into its inverse.
fn invert<const N: usize>(a: &mut [[f64; N]; N]) {
    for p in 0..N {
        let d = 1.0 / a[p][p];
        a[p][p] = 1.0;
        a[p].iter_mut().for_each(|v| *v *= d);
        let row = a[p];
        for (i, r) in a.iter_mut().enumerate().filter(|(i, _)| *i != p) {
            let f = std::mem::replace(&mut r[p], 0.0);
            debug_assert!(i != p);
            for j in 0..N {
                r[j] -= f * row[j];
            }
        }
    }
}

impl Element {
    fn new(h: [f64; 3], poisson: f64) -> Element {
        let shear = 0.5 / (1.0 + poisson);
        let side = poisson / ((1.0 + poisson) * (1.0 - 2.0 * poisson));
        let stress = |e: [f64; 6]| {
            let sum = side * (e[0] + e[1] + e[2]);
            [sum + 2.0 * shear * e[0], sum + 2.0 * shear * e[1], sum + 2.0 * shear * e[2], shear * e[3], shear * e[4], shear * e[5]]
        };
        // strain from a movement in direction `a` with the gradient `g`
        let strain = |a: usize, g: [f64; 3]| {
            let mut e = [0.0; 6];
            e[a] = g[a];
            match a {
                0 => (e[3], e[5]) = (g[1], g[2]),
                1 => (e[3], e[4]) = (g[0], g[2]),
                _ => (e[4], e[5]) = (g[1], g[0]),
            }
            e
        };
        const ALL: usize = DOF + 9;
        let mut k = vec![[0.0f64; ALL]; ALL];
        let mut load = [0.0; DOF];
        let weight = h[0] * h[1] * h[2] / 8.0;
        let q = 1.0 / 3f64.sqrt();
        for p in 0..8 {
            let at = [0, 1, 2].map(|a| if p >> a & 1 == 1 { q } else { -q });
            let mut b = [[0.0; 6]; ALL];
            for n in 0..NODES {
                let s = [0, 1, 2].map(|a| if n >> a & 1 == 1 { 1.0 } else { -1.0 });
                let f = [0, 1, 2].map(|a| 1.0 + s[a] * at[a]);
                let g = [s[0] * f[1] * f[2] / 8.0 * 2.0 / h[0], f[0] * s[1] * f[2] / 8.0 * 2.0 / h[1], f[0] * f[1] * s[2] / 8.0 * 2.0 / h[2]];
                for a in 0..3 {
                    b[3 * n + a] = strain(a, g);
                }
            }
            for mode in 0..3 {
                let mut g = [0.0; 3];
                g[mode] = -2.0 * at[mode] * 2.0 / h[mode];
                for a in 0..3 {
                    b[DOF + 3 * mode + a] = strain(a, g);
                }
            }
            let full = stress([1.0, 1.0, 1.0, 0.0, 0.0, 0.0]);
            for i in 0..ALL {
                let s = stress(b[i]);
                for j in 0..ALL {
                    k[i][j] += weight * (0..6).map(|c| s[c] * b[j][c]).sum::<f64>();
                }
                if i < DOF {
                    load[i] += weight * (0..6).map(|c| full[c] * b[i][c]).sum::<f64>();
                }
            }
        }
        // Remove the extra modes: they belong to one block only.
        let mut inner = [[0.0; 9]; 9];
        for i in 0..9 {
            inner[i].copy_from_slice(&k[DOF + i][DOF..]);
        }
        invert(&mut inner);
        let mut out = [[0.0; DOF]; DOF];
        for i in 0..DOF {
            for j in 0..DOF {
                let mut v = k[i][j];
                for a in 0..9 {
                    for b in 0..9 {
                        v -= k[i][DOF + a] * inner[a][b] * k[DOF + b][j];
                    }
                }
                out[i][j] = v;
            }
        }
        Element { k: out, load }
    }
}

/// One block: its cell, the part that is plastic (0 to 1), and the group that brings it.
#[derive(Debug, Clone, Copy)]
pub struct Block {
    pub cell: [usize; 3],
    pub fill: f64,
    pub group: usize,
    /// Area on the plate (mm²).
    pub foot: f64,
}

/// The bond to the plate: stiffness (N/mm³) and limit (MPa).
#[derive(Debug, Clone, Copy)]
pub struct Plate {
    pub stiffness: f64,
    pub limit: f64,
}

pub struct Solid {
    element: Element,
    /// Nodes in x, y and z.
    pub size: [usize; 3],
    h: [f64; 3],
    /// Number of each node of the grid, or `u32::MAX`.
    number: Vec<u32>,
    pub blocks: Vec<Block>,
    corner: Vec<[u32; NODES]>,
    /// The node above each node, if a block is between them, or `u32::MAX`.
    above: Vec<u32>,
    /// Modulus × fill (MPa). 0: the block is not there yet.
    modulus: Vec<f64>,
    strain: Vec<f64>,
    force: Vec<[f64; DOF]>,
    /// Movement of each node since it came (mm).
    pub moved: Vec<f64>,
    pub here: Vec<bool>,
    fixed: Vec<bool>,
    plate: Option<Plate>,
    /// Area on the plate and state of the bond, for each node.
    foot: Vec<f64>,
    pub loose: Vec<bool>,
    /// Steps of the solver: the work.
    pub steps: u64,
    /// Stop at this time.
    pub until: Option<std::time::Instant>,
    pub late: bool,
}

impl Solid {
    pub fn new(h: [f64; 3], cells: [usize; 3], poisson: f64, plate: Option<Plate>, blocks: Vec<Block>) -> Solid {
        let size = cells.map(|n| n + 1);
        let mut number = vec![u32::MAX; size.iter().product()];
        let mut corner = Vec::with_capacity(blocks.len());
        for b in &blocks {
            corner.push([0, 1, 2, 3, 4, 5, 6, 7].map(|n: usize| {
                let c = [0, 1, 2].map(|a| b.cell[a] + (n >> a & 1));
                (c[2] * size[1] + c[1]) * size[0] + c[0]
            }));
        }
        corner.iter().flatten().for_each(|&i| number[i] = 0);
        let mut nodes = 0;
        for n in number.iter_mut().filter(|n| **n == 0) {
            *n = nodes;
            nodes += 1;
        }
        let corner: Vec<[u32; NODES]> = corner.iter().map(|c| c.map(|i| number[i])).collect();
        let nodes = nodes as usize;
        let mut foot = vec![0.0; nodes];
        for (b, c) in blocks.iter().zip(&corner) {
            c[..4].iter().for_each(|&n| foot[n as usize] += b.foot / 4.0);
        }
        let mut above = vec![u32::MAX; nodes];
        corner.iter().for_each(|c| (0..4).for_each(|k| above[c[k] as usize] = c[k + 4]));
        Solid {
            above, element: Element::new(h, poisson), size, h, number, modulus: vec![0.0; blocks.len()], strain: vec![0.0; blocks.len()],
            force: vec![[0.0; DOF]; blocks.len()], blocks, corner, moved: vec![0.0; 3 * nodes], here: vec![false; nodes],
            fixed: vec![false; 3 * nodes], plate, foot, loose: vec![false; nodes], steps: 0, until: None, late: false,
        }
    }

    /// The node at a place of the grid.
    pub fn node(&self, at: [usize; 3]) -> Option<usize> {
        let i = (at[2] * self.size[1] + at[1]) * self.size[0] + at[0];
        self.number.get(i).filter(|n| **n != u32::MAX).map(|n| *n as usize)
    }

    /// Hold the nodes of the grid where `f` says so, for each direction.
    pub fn hold(&mut self, f: impl Fn([usize; 3]) -> [bool; 3]) {
        for z in 0..self.size[2] {
            for y in 0..self.size[1] {
                for x in 0..self.size[0] {
                    if let Some(n) = self.node([x, y, z]) {
                        self.fixed[3 * n..3 * n + 3].copy_from_slice(&f([x, y, z]));
                    }
                }
            }
        }
    }

    /// Give a block its modulus (MPa, for full plastic) and its total shrinkage strain.
    /// The strain changes the forces in the next `balance`. A softer block loses its stress in the same ratio.
    pub fn set(&mut self, block: usize, modulus: f64, strain: f64) {
        let new = modulus * self.blocks[block].fill;
        let old = self.modulus[block];
        if old == 0.0 {
            self.strain[block] = 0.0;
            self.corner[block].iter().for_each(|&n| self.here[n as usize] = true);
        } else if new < old {
            self.force[block].iter_mut().for_each(|f| *f *= new / old);
        }
        self.modulus[block] = new;
        let more = new * (strain - self.strain[block]);
        self.strain[block] = strain;
        for (f, l) in self.force[block].iter_mut().zip(&self.element.load) {
            *f -= more * l;
        }
    }

    fn multiply(&self, x: &[f64], spring: &[[f64; 3]], y: &mut [f64]) {
        y.fill(0.0);
        for (c, &e) in self.corner.iter().zip(&self.modulus).filter(|(_, e)| **e > 0.0) {
            let (mut a, mut b) = ([0.0; DOF], [0.0; DOF]);
            for (n, &i) in c.iter().enumerate() {
                a[3 * n..3 * n + 3].copy_from_slice(&x[3 * i as usize..3 * i as usize + 3]);
            }
            for (v, row) in a.iter().zip(&self.element.k) {
                for i in 0..DOF {
                    b[i] += v * row[i];
                }
            }
            for (n, &i) in c.iter().enumerate() {
                for d in 0..3 {
                    y[3 * i as usize + d] += e * b[3 * n + d];
                }
            }
        }
        for (i, s) in spring.iter().flatten().enumerate() {
            y[i] = if self.fixed[i] { 0.0 } else { y[i] + s * x[i] };
        }
    }

    /// The remaining force at each node: what still moves the plastic.
    fn rest(&self, outside: &[f64], spring: &[[f64; 3]]) -> Vec<f64> {
        let mut r = if outside.is_empty() { vec![0.0; self.moved.len()] } else { outside.to_vec() };
        for ((c, f), _) in self.corner.iter().zip(&self.force).zip(&self.modulus).filter(|(_, e)| **e > 0.0) {
            for (n, &i) in c.iter().enumerate() {
                for d in 0..3 {
                    r[3 * i as usize + d] -= f[3 * n + d];
                }
            }
        }
        for (i, s) in spring.iter().flatten().enumerate() {
            r[i] = if self.fixed[i] || !self.here[i / 3] { 0.0 } else { r[i] - s * self.moved[i] };
        }
        r
    }

    /// Solve for the next movement: conjugate gradients, and an exact solution for each column of nodes as a first step.
    /// `goal`: the remaining force that is sufficient; 0 takes it from this call.
    fn solve(&mut self, mut r: Vec<f64>, spring: &[[f64; 3]], goal: &mut f64) -> Vec<f64> {
        let n = self.here.len();
        // Stiffness of each node, and between a node and the one above it.
        let mut inverse = vec![[[0.0f64; 3]; 3]; n];
        let mut up = vec![[[0.0f64; 3]; 3]; n];
        for (c, &e) in self.corner.iter().zip(&self.modulus).filter(|(_, e)| **e > 0.0) {
            for (k, &i) in c.iter().enumerate() {
                for a in 0..3 {
                    for b in 0..3 {
                        inverse[i as usize][a][b] += e * self.element.k[3 * k + a][3 * k + b];
                        if k < 4 {
                            up[i as usize][a][b] += e * self.element.k[3 * k + a][3 * (k + 4) + b];
                        }
                    }
                }
            }
        }
        let free = |i: usize, a: usize| !self.fixed[3 * i + a] && self.here[i];
        for i in 0..n {
            for a in 0..3 {
                if !free(i, a) {
                    (0..3).for_each(|b| (inverse[i][a][b], inverse[i][b][a]) = (0.0, 0.0));
                    inverse[i][a][a] = 1.0;
                } else {
                    inverse[i][a][a] += spring[i][a];
                }
                for b in 0..3 {
                    if self.above[i] == u32::MAX || !free(i, a) || !free(self.above[i] as usize, b) {
                        up[i][a][b] = 0.0;
                    }
                }
            }
        }
        // The numbers of the nodes go up with the height: the node below is always complete.
        for i in 0..n {
            invert(&mut inverse[i]);
            if self.above[i] != u32::MAX {
                let (s, u) = (inverse[i], up[i]);
                let t: [[f64; 3]; 3] = [0, 1, 2].map(|a| [0, 1, 2].map(|b| (0..3).map(|c| s[a][c] * u[c][b]).sum()));
                let d = &mut inverse[self.above[i] as usize];
                for a in 0..3 {
                    for b in 0..3 {
                        d[a][b] -= (0..3).map(|c| u[c][a] * t[c][b]).sum::<f64>();
                    }
                }
            }
        }
        let apply = |r: &[f64], z: &mut [f64]| {
            z.copy_from_slice(r);
            for i in 0..n {
                let v: [f64; 3] = [0, 1, 2].map(|a| (0..3).map(|b| inverse[i][a][b] * z[3 * i + b]).sum());
                z[3 * i..3 * i + 3].copy_from_slice(&v);
                if self.above[i] != u32::MAX {
                    let j = 3 * self.above[i] as usize;
                    (0..3).for_each(|a| z[j + a] -= (0..3).map(|b| up[i][b][a] * v[b]).sum::<f64>());
                }
            }
            for i in (0..n).rev().filter(|i| self.above[*i] != u32::MAX) {
                let j = 3 * self.above[i] as usize;
                let w: [f64; 3] = [0, 1, 2].map(|a| (0..3).map(|b| up[i][a][b] * z[j + b]).sum());
                (0..3).for_each(|a| z[3 * i + a] -= (0..3).map(|b| inverse[i][a][b] * w[b]).sum::<f64>());
            }
        };
        let dot = |a: &[f64], b: &[f64]| a.iter().zip(b).map(|(a, b)| a * b).sum::<f64>();
        let (mut x, mut z, mut q) = (vec![0.0; 3 * n], vec![0.0; 3 * n], vec![0.0; 3 * n]);
        apply(&r, &mut z);
        let mut p = z.clone();
        let mut rz = dot(&r, &z);
        if *goal == 0.0 {
            *goal = rz * EXACT * EXACT;
        }
        let (mut steps, mut late) = (0, false);
        for step in 0..MOST_STEPS {
            if rz <= *goal || rz < 1e-24 {
                break;
            }
            if step % 64 == 0 && self.until.is_some_and(|t| std::time::Instant::now() > t) {
                late = true;
                break;
            }
            self.multiply(&p, spring, &mut q);
            let a = rz / dot(&p, &q);
            for i in 0..3 * n {
                x[i] += a * p[i];
                r[i] -= a * q[i];
            }
            apply(&r, &mut z);
            let next = dot(&r, &z);
            let b = next / rz;
            rz = next;
            for i in 0..3 * n {
                p[i] = z[i] + b * p[i];
            }
            steps += 1;
        }
        self.steps += steps;
        self.late |= late;
        x
    }

    /// Move the plastic until all forces are in balance, and break the bonds that carry too much.
    pub fn balance(&mut self, outside: &[f64]) {
        let hardest = self.modulus.iter().copied().fold(0.0, f64::max);
        let weak = WEAK * hardest * self.h[0];
        let mut goal = 0.0;
        for _ in 0..MOST_BREAKS {
            let spring: Vec<[f64; 3]> = (0..self.here.len()).map(|i| {
                let s = self.plate.map_or(0.0, |p| p.stiffness * self.foot[i]);
                match self.loose[i] {
                    false => [weak + s; 3],
                    // Loose plastic can push on the plate, but not pull.
                    true => [weak, weak, weak + if self.moved[3 * i + 2] < 0.0 { s } else { 0.0 }],
                }
            }).collect();
            let r = self.rest(outside, &spring);
            let x = self.solve(r, &spring, &mut goal);
            if self.late {
                return;
            }
            for (i, v) in x.iter().enumerate() {
                self.moved[i] += v;
            }
            for (b, c) in self.corner.iter().enumerate().filter(|(b, _)| self.modulus[*b] > 0.0) {
                let mut a = [0.0; DOF];
                for (n, &i) in c.iter().enumerate() {
                    a[3 * n..3 * n + 3].copy_from_slice(&x[3 * i as usize..3 * i as usize + 3]);
                }
                for (v, row) in a.iter().zip(&self.element.k) {
                    for i in 0..DOF {
                        self.force[b][i] += self.modulus[b] * v * row[i];
                    }
                }
            }
            let Some(plate) = self.plate else { return };
            let tension = |i: usize| if self.loose[i] || self.foot[i] <= 0.0 { 0.0 } else { plate.stiffness * self.moved[3 * i + 2] };
            let most = (0..self.here.len()).map(tension).fold(0.0, f64::max);
            let free: Vec<usize> = (0..self.here.len()).filter(|&i| tension(i) > plate.limit.max(0.7 * most)).collect();
            // A loose node that is now on the other side of the plate changes the balance too.
            let side = (0..self.here.len()).any(|i| self.loose[i] && (spring[i][2] > 2.0 * weak) != (self.moved[3 * i + 2] < 0.0));
            if free.is_empty() && !side {
                return;
            }
            free.iter().for_each(|&i| self.loose[i] = true);
        }
    }

    /// The largest tension at the plate (MPa).
    pub fn tension(&self) -> f64 {
        let k = self.plate.map_or(0.0, |p| p.stiffness);
        (0..self.here.len()).filter(|&i| self.foot[i] > 0.0 && !self.loose[i]).map(|i| k * self.moved[3 * i + 2]).fold(0.0, f64::max)
    }

    /// Area on the plate, and the part of it that came loose (mm²).
    pub fn feet(&self) -> (f64, f64) {
        let sum = |f: &dyn Fn(usize) -> bool| (0..self.foot.len()).filter(|&i| f(i)).map(|i| self.foot[i]).sum();
        (sum(&|_| true), sum(&|i| self.loose[i]))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bar(n: [usize; 3], group: impl Fn([usize; 3]) -> usize) -> Vec<Block> {
        let mut out = Vec::new();
        for z in 0..n[2] {
            for y in 0..n[1] {
                for x in 0..n[0] {
                    out.push(Block { cell: [x, y, z], fill: 1.0, group: group([x, y, z]), foot: 0.0 });
                }
            }
        }
        out
    }

    fn near(a: f64, b: f64, part: f64) {
        assert!((a - b).abs() <= part * b.abs(), "{a} is not near {b}");
    }

    /// A beam with a force at its end: the formula F·L³/(3·E·I), with blocks that are 5 times longer than high.
    #[test]
    fn beam_bends_as_the_formula_says() {
        let (n, h) = ([20, 2, 2], [2.0, 1.0, 0.4]);
        let mut s = Solid::new(h, n, 0.0, None, bar(n, |_| 0));
        s.hold(|p| [p[0] == 0; 3]);
        (0..s.blocks.len()).for_each(|b| s.set(b, 2000.0, 0.0));
        let mut f = vec![0.0; s.moved.len()];
        for y in 0..3 {
            for z in 0..3 {
                f[3 * s.node([20, y, z]).unwrap() + 2] = 0.01 / 9.0;
            }
        }
        s.balance(&f);
        near(s.moved[3 * s.node([20, 1, 1]).unwrap() + 2], 0.01 * 40f64.powi(3) / (3.0 * 2000.0 * 2.0 * 0.8f64.powi(3) / 12.0), 0.02);
    }

    /// Free plastic that cools becomes smaller in all directions, without stress.
    #[test]
    fn free_plastic_shrinks_without_stress() {
        let n = [6, 5, 4];
        let mut s = Solid::new([1.0, 1.0, 0.5], n, 0.36, None, bar(n, |_| 0));
        s.hold(|p| [p == [0, 0, 0], p[0] == 0 && p[1] == 0 && p[2] == 0 || p == [1, 0, 0], p[2] == 0 && p[0] < 2 && p[1] < 2]);
        (0..s.blocks.len()).for_each(|b| s.set(b, 2000.0, -0.002));
        s.balance(&[]);
        near(s.moved[3 * s.node([6, 0, 0]).unwrap()], -0.012, 1e-3);
        near(s.moved[3 * s.node([0, 0, 4]).unwrap() + 2], -0.004, 1e-3);
        let most = s.force.iter().flatten().fold(0.0f64, |a, f| a.max(f.abs()));
        assert!(most < 1e-3, "{most}");
    }

    /// Two layers, and only the upper one shrinks: the radius of Timoshenko, 1.5 · strain / height.
    #[test]
    fn two_layers_curl() {
        let n = [40, 2, 2];
        let mut s = Solid::new([1.0, 1.0, 0.2], n, 0.0, None, bar(n, |c| c[2]));
        s.hold(|p| [p[0] == 0, p[1] == 0, p[0] == 0 && p[2] == 0]);
        for b in 0..s.blocks.len() {
            s.set(b, 2000.0, if s.blocks[b].group == 1 { -4e-4 } else { 0.0 });
        }
        s.balance(&[]);
        near(s.moved[3 * s.node([40, 0, 0]).unwrap() + 2], 1.5 * 4e-4 / 0.4 * 1600.0 / 2.0, 0.03);
    }

    /// Hollow cylinders of Snapp and others (r 20, h 30, wall 0.78, floor and lid 0.9 mm): the force at the top edge that
    /// removed them from polyimide. This gives the limit of the bond in materials/.
    #[test]
    fn force_that_removes_a_cylinder() {
        let (h, n) = ([1.0, 1.0, 1.0], [42, 42, 30]);
        let mut blocks = Vec::new();
        for z in 0..30 {
            for y in 0..42 {
                for x in 0..42 {
                    let part = |inner: f64| {
                        let mut sum = 0.0;
                        for i in 0..100 {
                            let r = ((x as f64 - 21.0) + (i % 10) as f64 / 10.0 + 0.05).hypot(y as f64 - 21.0 + (i / 10) as f64 / 10.0 + 0.05);
                            sum += if (inner..20.0).contains(&r) { 0.01 } else { 0.0 };
                        }
                        sum
                    };
                    let (disk, ring) = (part(0.0), part(19.22));
                    let fill = if z == 0 || z == 29 { 0.9 * disk } else { ring };
                    if fill > 0.02 {
                        blocks.push(Block { cell: [x, y, z], fill, group: 0, foot: if z == 0 { disk } else { 0.0 } });
                    }
                }
            }
        }
        let tension = |modulus: f64, force: f64| {
            let mut s = Solid::new(h, n, 0.36, Some(Plate { stiffness: crate::shape::PLATE, limit: 1e9 }), blocks.clone());
            (0..s.blocks.len()).for_each(|b| s.set(b, modulus, 0.0));
            let mut f = vec![0.0; s.moved.len()];
            let edge: Vec<usize> = (0..43).filter_map(|y| (0..3).find_map(|x| s.node([x, y, 30]))).collect();
            edge.iter().for_each(|n| f[3 * n] = force / edge.len() as f64);
            s.balance(&f);
            s.tension()
        };
        // 50 °C: 58 N. 60 °C: 97 N. The modulus is that of PLA in materials/.
        near(tension(1603.0, 58.0), 0.95, 0.03);
        near(tension(1000.0, 97.0), 1.81, 0.03);
    }
}
