import subprocess
import sys

from lutty.__main__ import main as lutty_main
from lutty.cli import analyze, diag, simulate


def test_cli_end_to_end(tmp_path):
    d = tmp_path / "d"
    assert diag.main(["-i", "acescg", "--width", "800", "--height", "450", "-n", "9",
                      "--no-preview", "-o", str(d)]) == 0
    assert simulate.main([str(d), "--sharpen", "0.5"]) == 0
    assert analyze.main([str(d)]) == 0
    assert (d / "analysis" / "report.txt").is_file()


def test_cli_errors(tmp_path, capsys):
    assert diag.main(["-i", "nope", "-o", str(tmp_path / "x")]) == 2
    assert "unknown input space" in capsys.readouterr().err
    assert analyze.main([str(tmp_path / "missing")]) == 2
    assert analyze.main([str(tmp_path), "--file", "bogus=x.png"]) == 2


def test_python_m_lutty():
    r = subprocess.run([sys.executable, "-m", "lutty"], capture_output=True, text=True)
    assert r.returncode == 2 and "diag" in r.stdout
    assert lutty_main(["--help"]) == 0


def test_shell_quoting_both_platforms():
    from lutty import shell
    args = ["lutty-analyze", r"C:\Proj ects\diag", "--file", '01_lattice=a "b"\\x.png', "", "plain"]
    for windows in (False, True):
        assert shell.split(shell.join(args, windows), windows) == args
    assert shell.join(["a b"], windows=True) == '"a b"'
    assert shell.join(["a b"], windows=False) == "'a b'"
