import io
import os
import zipfile

import roleqc

HERE = os.path.dirname(__file__)
FIXTURE = os.path.join(HERE, "fixtures", "sample_role.xml")


def test_parse_number():
    assert roleqc.parse_number("6800") == 6800
    assert roleqc.parse_number("4 000,00") == 4000
    assert roleqc.parse_number("50.00") == 50
    assert roleqc.parse_number("") is None
    assert roleqc.parse_number(None) is None


def test_iter_units_and_row():
    with open(FIXTURE, "rb") as fh:
        units = list(roleqc.iter_units(fh))
    assert len(units) == 2

    header, leaves = units[0]
    assert header == {"VERSION": "2.9", "RLM01A": "66023", "RLM02A": "2026"}

    row = roleqc.unit_to_row(*units[0])
    assert row["municipalite"] == "66023"
    assert row["annee_role"] == "2026"
    assert row["matricule"] == "0000267621"          # RL0104A+B+C
    assert row["nom_rue"] == "RUE SAINTE-CATHERINE"
    assert row["valeur_terrain"] == 6800
    assert row["valeur_batiment"] == 13700
    assert row["valeur_immeuble"] == 20500
    assert row["valeur_immeuble_anterieure"] == 8700
    # terrain + bâtiment == immeuble (the schema invariant)
    assert row["valeur_terrain"] + row["valeur_batiment"] == row["valeur_immeuble"]
    assert row["data"]["RL0307A"] == "1965"          # full tag set retained

    # A unit with no building: valeur_batiment absent -> None.
    row2 = roleqc.unit_to_row(*units[1])
    assert row2["valeur_batiment"] is None
    assert row2["valeur_immeuble"] == 6800


def test_streaming_over_zip_member():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.write(FIXTURE, "RL66023_2026.xml")
    buf.seek(0)
    with zipfile.ZipFile(buf) as zf:
        with zf.open("RL66023_2026.xml") as fh:
            assert sum(1 for _ in roleqc.iter_units(fh)) == 2
