//! Minimal, allocation-free G-code line parsing.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Code {
    /// G<n>.<sub>
    G(u16, u16),
    /// M<n>.<sub>
    M(u16, u16),
    /// T<n>
    T(i64),
    Other,
}

/// Upper-case letter parameters of one command (`X10.5`, `E-.4`, ...).
#[derive(Debug, Clone, Copy, Default)]
pub struct Params {
    vals: [f64; 26],
    has: u32,
    bare: u32,
}

impl Params {
    pub fn get(&self, c: u8) -> Option<f64> {
        let i = (c - b'A') as usize;
        if self.has & (1 << i) != 0 {
            Some(self.vals[i])
        } else {
            None
        }
    }

    /// Letter present, with or without a value (`G28 X`).
    pub fn present(&self, c: u8) -> bool {
        let i = (c - b'A') as usize;
        (self.has | self.bare) & (1 << i) != 0
    }
}

/// Split a raw line into (code text, comment text without the `;`).
pub fn split_comment(raw: &str) -> (&str, &str) {
    match raw.find(';') {
        Some(p) => (&raw[..p], raw[p + 1..].trim()),
        None => (raw, ""),
    }
}

/// Parse the command word. Returns the code and the remaining argument text.
pub fn parse_code(s: &str) -> (Code, &str) {
    let s = s.trim_start();
    let b = s.as_bytes();
    if b.is_empty() {
        return (Code::Other, s);
    }
    let letter = b[0].to_ascii_uppercase();
    if !matches!(letter, b'G' | b'M' | b'T') {
        return (Code::Other, s);
    }
    let mut i = 1;
    let mut n: i64 = 0;
    let mut digits = 0;
    while i < b.len() && b[i].is_ascii_digit() {
        n = n * 10 + (b[i] - b'0') as i64;
        i += 1;
        digits += 1;
    }
    if digits == 0 {
        return (Code::Other, s);
    }
    let mut sub = 0u16;
    if i < b.len() && b[i] == b'.' {
        i += 1;
        while i < b.len() && b[i].is_ascii_digit() {
            sub = sub * 10 + (b[i] - b'0') as u16;
            i += 1;
        }
    }
    let code = match letter {
        b'G' => Code::G(n as u16, sub),
        b'M' => Code::M(n as u16, sub),
        _ => Code::T(n),
    };
    (code, &s[i..])
}

pub fn parse_params(s: &str) -> Params {
    let b = s.as_bytes();
    let mut p = Params::default();
    let mut i = 0;
    while i < b.len() {
        let c = b[i];
        if c.is_ascii_uppercase() {
            let idx = (c - b'A') as usize;
            let start = i + 1;
            let mut j = start;
            while j < b.len() && (b[j].is_ascii_digit() || matches!(b[j], b'.' | b'-' | b'+')) {
                j += 1;
            }
            if j > start {
                match s[start..j].parse::<f64>() {
                    Ok(v) => {
                        p.vals[idx] = v;
                        p.has |= 1 << idx;
                    }
                    Err(_) => p.bare |= 1 << idx,
                }
            } else {
                p.bare |= 1 << idx;
            }
            i = j.max(i + 1);
        } else {
            i += 1;
        }
    }
    p
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_moves_and_subcodes() {
        let (c, rest) = parse_code("G1 X10.5 Y-.25 E.0132 F6000");
        assert_eq!(c, Code::G(1, 0));
        let p = parse_params(rest);
        assert_eq!(p.get(b'X'), Some(10.5));
        assert_eq!(p.get(b'Y'), Some(-0.25));
        assert_eq!(p.get(b'E'), Some(0.0132));
        assert_eq!(p.get(b'F'), Some(6000.0));
        let (c, rest) = parse_code("M620.11 S1 I0 E-18");
        assert_eq!(c, Code::M(620, 11));
        assert_eq!(parse_params(rest).get(b'E'), Some(-18.0));
        let (c, rest) = parse_code("G28 X");
        assert_eq!(c, Code::G(28, 0));
        let p = parse_params(rest);
        assert!(p.present(b'X') && p.get(b'X').is_none());
        assert_eq!(parse_code("T255").0, Code::T(255));
        // lowercase words (M1002 judge_flag xyz) are not parameters
        assert!(!parse_params(" judge_flag g29_before_print_flag").present(b'J'));
    }
}
