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
    w = render_window(dat, info, 10, 10, "double_banana", 1.0, 70.0, 60, 1000)
    assert w.decimated and w.data.shape == (19, 1000) and w.n_samples == 2560
    assert np.isfinite(w.data).all()


def test_trends(study_root):
    info, _ = read_lay(str(study_root / "icu" / "alpha.lay"))
    t = compute_trends(str(study_root / "icu" / "alpha.dat"), info, max_columns=50)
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
    info, _ = read_lay(str(study_root / "icu" / "alpha.lay"))
    t = compute_trends(str(study_root / "icu" / "alpha.dat"), info, max_columns=50)
    adr = np.array(t["ratios"]["adr"]["left"])
    times = np.array(t["times"])
    # Left-sided 3 Hz discharge lowers the left alpha/delta ratio during the seizure.
    assert adr[(times > 135) & (times < 160)].mean() < adr[times < 100].mean()
    assert all(0 <= v <= 100 for v in t["ratios"]["suppression"]["left"])
