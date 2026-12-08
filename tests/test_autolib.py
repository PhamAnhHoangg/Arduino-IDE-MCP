"""check_sketch installs the libraries a pasted sketch needs, then compiles again."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fakes import fake_cli  # noqa: E402
from test_v011 import _call  # noqa: E402

CODE = ("#include <DHT.h>\n#include <NewPing.h>\n#include \"mine.h\"\n"
        "void setup(){} void loop(){}\n")


def test_missing_libraries_install_themselves(tmp_path):
    env = fake_cli(tmp_path / "cli")
    d = tmp_path / "weather"
    d.mkdir()
    (d / "weather.ino").write_text(CODE.replace('#include "mine.h"\n', ""))
    out = _call(tmp_path, [("check_sketch", {"sketch_path": str(d), "fqbn": "arduino:avr:uno"}),
                           ("check_sketch", {"sketch_path": str(d), "fqbn": "arduino:avr:uno"})], env)
    first, again = out
    assert "INSTALLED MISSING LIBRARIES: DHT sensor library (for DHT.h), NewPing (for NewPing.h)" in first
    assert "COMPILE OK weather.ino" in first and "MISSING LIBRARY" not in first
    assert "COMPILE OK" in again and "INSTALLED" not in again


def test_unknown_library_still_asks(tmp_path):
    env = fake_cli(tmp_path / "cli")
    out = _call(tmp_path, [("check_sketch", {"code": "#include <NoSuchLib.h>\nvoid setup(){} void loop(){}",
                                             "fqbn": "arduino:avr:uno"})], env)[0]
    assert "COMPILE FAILED" in out and "MISSING LIBRARY for NoSuchLib.h" in out and "INSTALLED" not in out


def test_best_match_like_the_real_index():
    import libfinder as lf
    real = [{"name": "DHTlib", "includes": ["dht.h"]}, {"name": "DHT sensor library", "includes": []},
            {"name": "AM2302-Sensor", "includes": []}]
    assert lf.best_match("DHT", real)["name"] == "DHT sensor library"
    assert lf.best_match("NewPing", [{"name": "NewPing", "includes": ["NewPing.h"]}])["name"] == "NewPing"
    assert lf.best_match("Foo", [{"name": "Foo Bar", "includes": []}])["name"] == "Foo Bar"     # first word
    assert lf.best_match("Foo", [{"name": "Foobar", "includes": []}]) is None
    assert [r["name"] for r in lf.rank("DHT", real)][:2] == ["DHTlib", "DHT sensor library"] or \
        lf.rank("DHT", real)[0]["name"] in ("DHTlib", "DHT sensor library")


def test_out_of_memory_is_not_a_code_error():
    import arduino_mcp as m
    msg = m._oom_reply("x\nfatal error: runtime: out of memory")
    assert msg.startswith("PC OUT OF MEMORY") and "not a problem in the code" in msg
    assert m._OOM.search("[WinError 1455] The paging file is too small for this operation to complete")
