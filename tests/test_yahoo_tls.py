"""libcurl cannot open a certificate file whose path has non-English letters, so an ASCII copy is used."""
import certifi

from backend.data import yahoo


def test_ascii_path_is_used_as_is(monkeypatch, tmp_path):
    monkeypatch.setattr(certifi, "where", lambda: "C:/plain/cacert.pem")
    assert yahoo.ascii_ca_bundle() == "C:/plain/cacert.pem"


def test_non_ascii_path_gets_an_identical_ascii_copy(monkeypatch, tmp_path):
    real = open(certifi.where(), "rb").read()
    odd = tmp_path / "\u6587\u6863"
    odd.mkdir()
    (odd / "cacert.pem").write_bytes(real)
    monkeypatch.setattr(certifi, "where", lambda: str(odd / "cacert.pem"))
    out = yahoo.ascii_ca_bundle()
    assert out.isascii() and open(out, "rb").read() == real


def test_certificate_checking_stays_on():
    assert yahoo.http_session().verify not in (False, None)
