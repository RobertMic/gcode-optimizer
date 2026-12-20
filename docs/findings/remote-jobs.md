# Remote jobs: heavy work on GitHub (2026-12-19)

Back to [FINDINGS.md](../FINDINGS.md). How to use them: `.agents/skills/run-remote-job/SKILL.md`.

## The options that we compared

| Option | Cost | Machine | Private models | Main problem |
|---|---|---|---|---|
| **A. This public repository (the user chose this)** | free, no limit on minutes | 4 processors, 16 GB, 6 h per job, 20 jobs at a time | only encrypted, with a key in a GitHub secret | run names and times stay public |
| B. A private repository for jobs | in a plan of $12 a month, about 2,000 minutes | 2 processors, 8 GB, same 6 h and 20 jobs | no encryption needed | slower, monthly limit, a second repository |
| C. Modal | $30 a month included, about 135 h of a machine like A | any size, GPUs too | another company gets the models | new account, our setup must be built again |
| D. GitHub Codespaces | 120 core-hours a month included, 30 h with 4 cores | 2 to 32 cores | private to the user | made for interactive work, not for one command and its result |
| E. Rented server | paid; prices not compared | any | the user controls it | the user must maintain it |

Prices and limits are from the pages of the companies on 2026-12-19; read them again before you decide something. Choose B if the user
mostly wants to run private models and does not want to manage a key. GitHub's terms permit only work that belongs to the project of the
repository; B does not change that. Sources: [limits](https://docs.github.com/en/actions/reference/limits),
[machines](https://docs.github.com/en/actions/reference/runners/github-hosted-runners),
[included usage](https://docs.github.com/en/billing/reference/product-usage-included),
[prices](https://docs.github.com/en/billing/reference/actions-runner-pricing),
[Codespaces](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces),
[terms](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features),
[Modal](https://modal.com/pricing).

## What we measured

- The spike, run 50544373039, three machines: 138 s in all. A machine was ready after 33 s without a cache (slicer 19 s, Rust tools 11 s).
  `compare.py` took 9 s for `sign.3mf` and 94 s for `boarding_pass.3mf`. The download took 2 s.
- `./dev job`, run 50546964149: a clean copy of `boarding_pass.3mf` on two machines, 53 s and 93 s. The second failed on purpose; both
  results came back. The print time was within 4 s of the original, with the same quality.
- Run 50546968767: an encrypted folder with a test key. The public log had none of its contents. OpenSSL on the Mac and on GitHub work together.
- Run 50554289928: a job with the real key, encrypted by the user with the key from the keychain, opened with the GitHub secret. Exit 0, 10 s.
  If the key does not exist or leaks, the skill has the steps.
- Run 50556133329: `./dev job --private` with the real key, a public sample on two machines. An assistant did all of it. The results came back
  open, and the public log had nothing of the files or the command. `./dev key --replace` is tested only with a stand-in for the keychain.
- `anonymize.py` on 12 local models: none refused, and all that our reader can read kept their shape. Nothing of them was sent.
- Two slices of one model differ a little: see [Bambu Studio](bambu-studio.md).

`./dev examine` uses this path for one version of a model (2026-12-20, both with exit code 0):

| Job | Time of the computation | Result |
|---|---|---|
| `sign.3mf`, `--private`, without `--accurate` | 30 s | The report came back decrypted. All hard checks good |
| `cup.stl`, public, `--accurate` | 210 s | All hard checks good; risks R2 and R8 |

Before this, two jobs stopped on the Mac, because `./dev job` refuses a commit that fails `tests/test_docs.py`. `./dev … | tail` hid that: the exit code was that of `tail`.

## Why it is made like this

- `gh workflow run FILE --ref BRANCH` uses the version and the inputs of BRANCH, but `main` must have a file with that name. To try a new
  workflow before that, give its content to `tests.yml` on a throw-away branch.
- The inputs of a run hold 65,535 characters. Half of the models in `projects/` are larger than 300 kB, so the files go through a branch.
- `max-parallel: 6`: 20 jobs can run at the same time, and a run of the tests needs 14.
- Each branch has its own caches, and a slicer cache has 229 MB of the 10 GB that GitHub gives. Thus a job removes its caches.
- The key is not in the command line of any program, as other programs on the Mac can read that.
- `./dev job --private` encrypts and decrypts by itself. The user wants to run no commands for it (2026-12-19). An assistant uses the key through
  `./dev` and never sees it. It makes or replaces the key only after a yes of the user.

## Not done

- Models of the user on GitHub. Only public samples were sent until now.
