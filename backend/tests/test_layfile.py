import numpy as np
import pytest

from app.datfile import read_window, sample_count
from app.eeg import build_montage, compute_trends, render_window
from app.layfile import LayError, parse_lay_text, read_lay, replace_comment_lines, sanitize_comment_text

LAY = (
    "[FileInfo]\r\nFile=C:\\Data\\..\\x\\study.dat\r\nFileType=Interleaved\r\nSamplingRate=200\r\n"
    "HeaderLength=0\r\nCalibration=0.5\r\nWaveformCount=3\r\nDataType=0\r\n"
    "[Patient]\r\nFirst=Jane\r\nLast=Doe\r\nID=123\r\n"
    "[ChannelMap]\r\nFp1=1\r\nF7=2\r\nECG=3\r\nBogus=9\r\n"
    "[Comments]\r\n1.500,0.000,0,100,Eyes closed, relaxed\r\n10.000,2.000,0,100,Other\r\n"
    "[Montage]\r\nX=Y\r\n"
)


def test_parse_basic():
    info = parse_lay_text(LAY)
    assert info.dat_filename == "study.dat"  # path components stripped
    assert info.sampling_rate == 200 and info.waveform_count == 3 and info.calibration == 0.5
    assert info.channels == [("Fp1", 0), ("F7", 1), ("ECG", 2)]  # out-of-range index dropped
    assert info.patient["Last"] == "Doe"
    assert [c.text for c in info.comments] == ["Eyes closed, relaxed", "Other"]


@pytest.mark.parametrize("bad", ["SamplingRate=0", "WaveformCount=5000", "DataType=3"])
def test_parse_rejects(bad):
    key = bad.split("=")[0]
    text = "\r\n".join(bad if ln.startswith(key + "=") else ln for ln in LAY.split("\r\n"))
    with pytest.raises(LayError):
        parse_lay_text(text)


def test_dat_traversal_name_is_basename_only():
    info = parse_lay_text(LAY.replace("C:\\Data\\..\\x\\study.dat", "../../etc/passwd"))
    assert info.dat_filename == "passwd"


def test_replace_comments_preserves_everything_else():
    raw = LAY.encode("latin-1")
    out = replace_comment_lines(raw, {"10.000,2.000,0,100,Other"}, ["20.000,0.000,0,100,New"]).decode("latin-1")
    assert "Other" not in out
    assert "1.500,0.000,0,100,Eyes closed, relaxed\r\n20.000,0.000,0,100,New\r\n[Montage]" in out
    assert out.replace("20.000,0.000,0,100,New\r\n", "") == LAY.replace("10.000,2.000,0,100,Other\r\n", "")


def test_replace_comments_adds_section():
    raw = b"[FileInfo]\nFile=a.dat"
    out = replace_comment_lines(raw, set(), ["1.000,0.000,0,100,x"])
    assert out == b"[FileInfo]\nFile=a.dat\n[Comments]\n1.000,0.000,0,100,x\n"


def test_sanitize():
    assert sanitize_comment_text("a\r\n[FileInfo]\x00b", 100) == "a  [FileInfo] b"
    assert sanitize_comment_text("x" * 50, 10) == "x" * 10


def test_read_window_and_montages(study_root):
    lay = study_root / "icu" / "alpha.lay"
    info, _ = read_lay(str(lay))
    dat = str(study_root / "icu" / "alpha.dat")
    assert sample_count(dat, info) == 3 * 60 * 256
    data, first = read_window(dat, info, 100, 256)
    assert data.shape == (20, 256) and first == 100
    data, first = read_window(dat, info, 10**9, 256)  # past end
    assert data.shape[1] == 0
    bb = build_montage(info, "double_banana")
    assert bb[0].label == "Fp1-F7" and len(bb) == 19  # 18 pairs + ECG
    from app.formats import open_recording

    rec = open_recording(str(lay), lambda p: True)
    w = render_window(rec, 10, 10, "double_banana", 1.0, 70.0, 60, 1000)
    assert w.decimated and w.data.shape == (19, 1000) and w.n_samples == 2560
    assert np.isfinite(w.data).all()


def test_trends(study_root):
    from app.formats import open_recording

    t = compute_trends(open_recording(str(study_root / "icu" / "alpha.lay"), lambda p: True), max_columns=50)
    assert set(t["spectrogram"]) == {"left", "right"}
    assert len(t["times"]) == len(t["spectrogram"]["left"]) > 0
    assert set(t["aeeg"]) == {"left", "right"}
    # The synthetic left-hemisphere seizure (120-165 s) raises left aEEG amplitude.
    times = np.array(t["times"])
    left = np.array(t["aeeg"]["left"]["max"])
    right = np.array(t["aeeg"]["right"]["max"])
    sz = (times > 135) & (times < 160)
    assert left[sz].mean() > 1.5 * right[sz].mean()


def test_ratio_trends(study_root):
    from app.formats import open_recording

    t = compute_trends(open_recording(str(study_root / "icu" / "alpha.lay"), lambda p: True), max_columns=50)
    adr = np.array(t["ratios"]["adr"]["left"])
    times = np.array(t["times"])
    # Left-sided 3 Hz discharge lowers the left alpha/delta ratio during the seizure.
    assert adr[(times > 135) & (times < 160)].mean() < adr[times < 100].mean()
    assert all(0 <= v <= 100 for v in t["ratios"]["suppression"]["left"])


@pytest.mark.parametrize("fmt", ["edf", "bdf"])
def test_edf_bdf_reader(tmp_path, fmt):
    import subprocess, sys, os

    from app.formats import open_recording

    subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "..", "tools", "make_sample_study.py"),
                    str(tmp_path), "--name", "zeta", "--minutes", "1", "--format", fmt], check=True)
    rec = open_recording(str(tmp_path / f"zeta.{fmt}"), lambda p: True)
    assert rec.format_id == fmt and rec.sampling_rate == 256
    assert len(rec.channels) == 20 and rec.channels[0][0] == "EEG Fp1"
    assert rec.sample_count() == 60 * 256
    assert rec.patient.name == "Zeta Test" and rec.patient.id == "SYNTH-ZETA"
    assert rec.test_date == "12/15/2026" and rec.test_time == "09:00:00"
    assert [(c.time, c.text) for c in rec.comments] == [(5.0, "Recording start (synthetic)"), (60.0 - 0, "Eyes closed")][: len(rec.comments)]
    assert rec.comments[0].text == "Recording start (synthetic)"
    data, first = rec.read(1000, 600)  # spans a record boundary
    assert data.shape == (20, 600) and first == 1000
    # Physical values round-trip within quantisation error and in a plausible µV range.
    assert np.abs(data[:19]).max() < 1000 and np.abs(data).max() > 5
    from app.eeg import build_montage

    assert build_montage(rec, "double_banana")[0].label == "Fp1-F7"


def test_edf_rejects_garbage(tmp_path):
    from app.formats import FormatError, open_recording

    p = tmp_path / "bad.edf"
    p.write_bytes(b"0       " + b"x" * 248)
    with pytest.raises(FormatError):
        open_recording(str(p), lambda p: True)
    p.write_bytes(b"nonsense")
    with pytest.raises(FormatError):
        open_recording(str(p), lambda p: True)


def _edf_header(ns: int, spr: int) -> bytes:
    def f(v, w):
        b = str(v).encode()[:w]
        return b + b" " * (w - len(b))

    h = f("0", 8) + f("X", 80) + f("X", 80) + f("01.01.20", 8) + f("00.00.00", 8) + f(256 * (ns + 1), 8)
    h += f("", 44) + f(1, 8) + f(1, 8) + f(ns, 4)
    for w, v in ((16, "A"), (80, ""), (8, "uV"), (8, -1), (8, 1), (8, -32768), (8, 32767), (80, ""), (8, spr), (32, "")):
        h += b"".join(f(v, w) for _ in range(ns))
    return h


def test_edf_huge_record_rejected(tmp_path):
    from app.formats import FormatError, open_recording

    ok = tmp_path / "ok.edf"
    ok.write_bytes(_edf_header(2, 1000) + b"\0" * 4000)
    assert open_recording(str(ok), lambda p: True).sampling_rate == 1000
    huge = tmp_path / "huge.edf"  # 40 x 999999 int16 samples = ~80 MB per record
    huge.write_bytes(_edf_header(40, 999_999))
    with pytest.raises(FormatError, match="too large"):
        open_recording(str(huge), lambda p: True)


REDUCED_LAY = (
    "[FileInfo]\r\nFile=r.dat\r\nFileType=Interleaved\r\nSamplingRate=256\r\nHeaderLength=0\r\n"
    "Calibration=0.0153\r\nWaveformCount=4\r\nDataType=0\r\n\r\n[ChannelMap]\r\nF7=1\r\nF8=2\r\nTP9=3\r\nTP10=4\r\n\r\n"
    "[SampleTimes]\r\n0=57107.948827\r\n\r\n[Patient]\r\nFirst=A\r\nLast=B\r\nTestTime=15:51:47.948827\r\n"
)


def test_reduced_electrode_set(tmp_path):
    """4-channel F7/F8/TP9/TP10 recordings (REMI-style) get a matching montage and trends."""
    from app.eeg import available_montages, build_montage
    from app.formats import open_recording

    (tmp_path / "r.lay").write_bytes(REDUCED_LAY.encode())
    rng = np.random.default_rng(0)
    (rng.normal(0, 2000, (256 * 60, 4))).astype("<i2").tofile(tmp_path / "r.dat")
    rec = open_recording(str(tmp_path / "r.lay"), lambda p: True)
    assert available_montages(rec) == ["reduced", "referential", "average"]
    assert [d.label for d in build_montage(rec, "reduced")] == [
        "F7", "TP9", "F7-TP9", "F8", "TP10", "F8-TP10", "F7-F8", "TP9-TP10", "F7-TP10", "F8-TP9",
    ]
    t = compute_trends(rec, max_columns=10)
    assert set(t["spectrogram"]) == {"left", "right"} and set(t["aeeg"]) == {"left", "right"}
    assert len(t["ratios"]["adr"]["left"]) == len(t["times"]) > 0


def test_full_1020_montages_unchanged(study_root):
    from app.eeg import available_montages
    from app.formats import open_recording

    rec = open_recording(str(study_root / "icu" / "alpha.lay"), lambda p: True)
    assert available_montages(rec) == ["referential", "average", "double_banana", "transverse"]


def test_rhythmicity_and_asymmetry_trends(study_root):
    from app.eeg import rhythmicity
    from app.formats import open_recording

    # A 6 Hz rhythm on a 1/f background stands out at 6 Hz and nowhere else.
    f = np.arange(1.0, 25.5, 0.5)
    bg = 100.0 / f
    peak = bg.copy()
    peak[f == 6.0] *= 40
    r = rhythmicity(f, np.stack([peak, peak, bg]))
    assert f[r.argmax()] == 6.0 and r.max() > 12 and np.median(r) < 1
    assert rhythmicity(f, np.stack([bg, bg])).max() < 0.5

    t = compute_trends(open_recording(str(study_root / "icu" / "alpha.lay"), lambda p: True), max_columns=50)
    times = np.array(t["times"])
    sz = (times > 135) & (times < 160)
    rf = np.array(t["rhythmicity"]["freqs"])
    assert rf[0] >= 1.0 and rf[-1] <= 25.0
    left = np.array(t["rhythmicity"]["data"]["left"])
    right = np.array(t["rhythmicity"]["data"]["right"])
    assert left.shape == (len(times), len(rf)) and left.min() >= 0 and left.max() <= 20
    # The synthetic left-sided 3 Hz seizure is rhythmic on the left near 3 Hz.
    near3 = (rf >= 2.5) & (rf <= 3.5)
    assert left[sz][:, near3].max(axis=1).mean() > 2 * right[sz][:, near3].max(axis=1).mean()
    assert left[sz][:, near3].max(axis=1).mean() > 2 * left[times < 100][:, near3].max(axis=1).mean()
    # And the power moves to the left: the asymmetry index goes negative.
    asym = np.array(t["ratios"]["asymmetry"]["all"])
    assert len(asym) == len(times) and np.abs(asym).max() <= 1
    assert asym[sz].mean() < -0.3 and abs(asym[times < 100].mean()) < 0.2
