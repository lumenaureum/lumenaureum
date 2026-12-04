import io
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import fresh_modules, signed_in_client
from clockpin import freeze_clock

E = {"REMOTE_ADDR": "127.0.0.1"}
SEAL = "Finish editing: the readable copies get encrypted"

def _studio(tmp_path, monkeypatch, folders):
    monkeypatch.setenv("CRM_DB", str(tmp_path / "crm.db"))
    monkeypatch.setenv("CRM_STORAGE_CFG", str(tmp_path / "storage.json"))
    monkeypatch.setenv("CRM_PHOTOS_ROOT", str(tmp_path / "photos"))
    monkeypatch.setenv("CRM_GALLERY_ROOT", str(tmp_path / "galleries"))
    monkeypatch.setenv("CRM_GALLERY_SYNC", "0")
    if folders:
        monkeypatch.setenv("CRM_PHOTO_FOLDERS", "1")
    else:
        monkeypatch.delenv("CRM_PHOTO_FOLDERS", raising=False)
    fresh_modules()
    import app as A
    freeze_clock(monkeypatch)
    c = signed_in_client(A)
    shoot = (date.today() - timedelta(days=12)).isoformat()
    shipped = (date.today() - timedelta(days=5)).isoformat()
    con = A.connect()
    con.execute("INSERT INTO households (name) VALUES ('Lane')")
    con.execute("INSERT INTO sessions (household_id, type, stage, shoot_date, sd_shipped) VALUES (1, 'family', 'delivered', ?, ?)",
                (shoot, shipped))
    con.commit(); con.close()
    return A, c, shoot

def test_uploaded_photos_get_no_seal_reminder(tmp_path, monkeypatch):
    A, c, _ = _studio(tmp_path, monkeypatch, folders=False)
    import photostore
    con = A.connect()
    row = photostore.start(con, 1, "export", "a.jpg", 3000)
    photostore.append(con, row, 0, io.BytesIO(b"J" * 3000), 3000)
    con.close()
    page = c.get("/", environ_base=E).data.decode()
    assert SEAL not in page and "exports seal" not in page

def test_a_plain_folder_keeps_the_reminder_with_its_explanation(tmp_path, monkeypatch):
    A, c, shoot = _studio(tmp_path, monkeypatch, folders=True)
    raw = tmp_path / "photos" / "raw" / shoot[:4] / f"{shoot}_lane"
    raw.mkdir(parents=True)
    (raw / "a.nef").write_bytes(b"raw")
    c.post("/session/1/raw", data={"raw_dir": str(raw) + "/"}, environ_base=E)
    page = c.get("/", environ_base=E).data.decode()
    assert SEAL in page
    assert "Your master key still opens them for a reprint" in page

