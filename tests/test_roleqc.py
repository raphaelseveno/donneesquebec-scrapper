import io
import os
import zipfile

import roleqc

HERE = os.path.dirname(__file__)
FIXTURE = os.path.join(HERE, "fixtures", "sample_role.xml")


def test_parse_number():
    assert roleqc.parse_number("425000") == 425000
    assert roleqc.parse_number("1 075 500") == 1075500
    assert roleqc.parse_number("12,50") == 12.5
    assert roleqc.parse_number("") is None
    assert roleqc.parse_number(None) is None


def test_iter_units_and_row():
    with open(FIXTURE, "rb") as fh:
        units = list(roleqc.iter_units(fh))
    assert len(units) == 2

    header, leaves = units[0]
    assert header.get("RLMHMUNIC") == "66023"
    assert leaves.get("RL0104A") == "9999-88-7766-5-000-0000"

    row = roleqc.unit_to_row(*units[0])
    assert row["municipalite"] == "66023"
    assert row["matricule"] == "9999-88-7766-5-000-0000"
    assert row["valeur_terrain"] == 425000
    assert row["valeur_batiment"] == 1075500
    assert row["valeur_immeuble"] == 1500500
    # Full tag set retained in JSONB regardless of typed-column guesses.
    assert row["data"]["RL0404A"] == "1500500"

    # Empty leaf -> absent from data, typed column -> None.
    row2 = roleqc.unit_to_row(*units[1])
    assert row2["valeur_batiment"] is None
    assert "RL0402B" not in row2["data"]


def test_streaming_over_zip_member():
    # The loader reads XML straight from a zip member; verify that path works.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.write(FIXTURE, "role_66023.xml")
    buf.seek(0)
    total = 0
    with zipfile.ZipFile(buf) as zf:
        with zf.open("role_66023.xml") as fh:
            total = sum(1 for _ in roleqc.iter_units(fh))
    assert total == 2
