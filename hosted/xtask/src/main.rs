//! Keep the root free of a Cargo workspace so freestanding packages retain
//! their own .cargo configuration, profiles and independent lockfiles.
use std::{
    env, fs,
    path::{Path, PathBuf},
    process::Command,
};
type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
const RV: &str = "riscv64imac-unknown-none-elf";
const LINUX: &str = "x86_64-unknown-linux-musl";

fn run(cmd: &mut Command) -> Result<()> {
    let status = cmd.status()?;
    if !status.success() {
        return Err(format!("{cmd:?} exited with {status}").into());
    }
    Ok(())
}
fn cargo(dir: &str, verb: &str) -> Command {
    let mut cmd = Command::new(env!("CARGO"));
    cmd.current_dir(dir).args([verb, "--locked"]);
    cmd
}

fn build(root: &Path, target: Option<&str>) -> Result<PathBuf> {
    let out = root.join("build");
    let dir = out.join("hosted");
    let mut cmd = cargo("hosted", "build");
    cmd.args(["--release", "--target-dir"]).arg(&dir);
    let (src, dest) = if let Some(triple) = target {
        cmd.args(["--target", triple]);
        (
            dir.join(triple).join("release/positron"),
            out.join("positron-linux"),
        )
    } else {
        (
            dir.join("release")
                .join(format!("positron{}", env::consts::EXE_SUFFIX)),
            out.join(if cfg!(windows) {
                "Positron.exe"
            } else {
                "positron"
            }),
        )
    };
    run(&mut cmd)?;
    fs::copy(src, &dest)?;
    println!("{}", dest.display());
    Ok(dest)
}
fn rv64(root: &Path, exe: &Path, mode: &str) -> Result<()> {
    let dir = root.join("build/cargo");
    run(cargo("gate", "build")
        .args(["--release", "--target", RV, "--target-dir"])
        .arg(&dir)
        .env_remove("RUSTFLAGS")
        .env_remove("CARGO_ENCODED_RUSTFLAGS"))?;
    run(Command::new(exe)
        .arg(mode)
        .arg(dir.join(RV).join("release/gate")))
}
fn main() -> Result<()> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap();
    env::set_current_dir(root)?;
    let args = env::args().skip(1).collect::<Vec<_>>();
    if args.len() > 1 {
        return Err("expected one task".into());
    }
    match args.first().map(String::as_str).unwrap_or("help") {
        "build" => {
            build(root, None)?;
        }
        "display-efi" => {
            let python = if cfg!(windows) { "python" } else { "python3" };
            run(Command::new(python).args(["-m", "tools.build_x86", "--display"]))?;
        }
        "linux" => {
            build(root, Some(LINUX))?;
        }
        #[cfg(windows)]
        mode @ ("display" | "display-test") => run(Command::new(build(root, None)?).arg(mode))?,
        "run" => run(Command::new(build(root, None)?).arg("shell"))?,
        mode @ ("rv64" | "rv64-shell") => rv64(root, &build(root, None)?,mode)?,
        task @ ("test" | "check") => {
            run(&mut cargo("hosted", "test"))?;
            let exe = build(root, None)?;
            run(Command::new(&exe).arg("verify"))?;
            if task == "check" {
                rv64(root, &exe,"rv64")?;
            }
        }
        "help" | "--help" | "-h" => println!(
            "cargo xtask build | run | display (Windows) | display-efi | test | rv64 | rv64-shell | check (test + rv64) | linux (x86_64 musl)"
        ),
        _ => return Err("unknown task, try cargo xtask help".into()),
    }
    Ok(())
}
