"""Check URBS commands against independently known basin identities."""

import csv
from io import StringIO

import pytest

import pyromb
from pyromb.core.attributes.basin import Basin
from pyromb.core.attributes.confluence import Confluence
from pyromb.core.attributes.reach import Reach

pytestmark = pytest.mark.urbs


def export(catchment: pyromb.Catchment) -> tuple[list[str], dict[int, tuple[str, float, float]]]:
    model = pyromb.URBS("example")
    vec, cat = model.splitVector(pyromb.Traveller(catchment).getVector(model))
    assert vec.startswith("example\n")
    assert "CATCHMENT DATA FILE = example.cat" in vec
    assert "! Error" not in vec
    commands = vec.splitlines()[5:-1]
    rows = list(csv.DictReader(StringIO(cat)))
    basins = {int(r["Index"]): (r["Name"], float(r["Area"]), float(r["Imperviousness"])) for r in rows}
    rain = [int(line.split("#")[1].split()[0]) for line in commands if "RAIN " in line]
    assert len(rows) == len(basins) == len(rain)
    assert set(rain) == set(basins)
    return commands, basins


@pytest.mark.parametrize(
    "reverse_nodes,reverse_reaches,expected",
    [
        (False, False, ["b1", "b2", "b4", "b3", "b5", "b6"]),
        (True, False, ["b1", "b2", "b4", "b3", "b5", "b6"]),
        (True, True, ["b3", "b5", "b2", "b1", "b4", "b6"]),
    ],
)
def test_six_basin_identity(vectors, reverse_nodes, reverse_reaches, expected) -> None:
    builder = pyromb.Builder()
    junctions = builder.confluence(vectors.confluences)
    basins = builder.basin(vectors.centroids, vectors.basins)
    reaches = builder.reach(vectors.reaches)
    if reverse_nodes:
        junctions.reverse()
        basins.reverse()
    if reverse_reaches:
        reaches.reverse()
    catchment = pyromb.Catchment(junctions, basins, reaches)
    catchment.connect()
    commands, rows = export(catchment)

    fi = {"b2": 0.5, "b4": 0.2}
    assert rows == {i: (name, 0.01, fi.get(name, 0.0)) for i, name in enumerate(expected, 1)}
    rain = [line for line in commands if "RAIN " in line]
    for i, name in enumerate(expected, 1):
        if name in {"b1", "b2", "b3"}:
            assert rain[i - 1] == f"RAIN #{i} L=0.112 Sc=0.100000"
        elif name in {"b4", "b5"}:
            assert rain[i - 1] == f"ADD RAIN #{i} L=0.071 Sc=0.100000"
    assert commands[-3:] == ["ROUTE L=0.050 Sc=0.010000", "ADD RAIN #6 L=0.050 Sc=0.010000", "PRINT. c1"]


def chain(first: int | None, second: int | None) -> pyromb.Catchment:
    a = Basin("Upper", 0, 0, 1.25, 0.2)
    b = Basin("Lower", 1000, 0, 3.5, 0.7)
    a.index = first
    b.index = second
    catchment = pyromb.Catchment(
        [Confluence("Outlet", 3000, 0, True)],
        [b, a],
        [Reach("R1", [(0, 0), (1000, 0)]), Reach("R2", [(1000, 0), (3000, 0)])],
    )
    catchment.connect()
    return catchment


@pytest.mark.parametrize("first,second,upper,lower", [(42, 7, 42, 7), (None, 1, 2, 1), (2, None, 2, 1)])
def test_explicit_indices(first, second, upper, lower) -> None:
    commands, rows = export(chain(first, second))
    assert commands == [
        f"RAIN #{upper} L=1.000 Sc=0.000000",
        f"ADD RAIN #{lower} L=2.000 Sc=0.000000",
        "PRINT. Outlet",
    ]
    assert rows == {upper: ("Upper", 1.25, 0.2), lower: ("Lower", 3.5, 0.7)}


@pytest.mark.parametrize("index", [7, 0, -1, True, 2.5, "3"])
def test_invalid_or_duplicate_index(index) -> None:
    with pytest.raises(ValueError, match="index"):
        pyromb.Traveller(chain(index, 7)).getVector(pyromb.URBS())


def test_dry_headwater_cannot_trigger_two_rain_commands_for_one_basin() -> None:
    # Starting on J used to visit B both before and after the tributary A.
    catchment = pyromb.Catchment(
        [Confluence("J", 0, 0), Confluence("O", 2000, 0, True)],
        [Basin("A", 1000, 1000), Basin("B", 1000, 0)],
        [
            Reach("JB", [(0, 0), (1000, 0)]),
            Reach("AB", [(1000, 1000), (1000, 0)]),
            Reach("BO", [(1000, 0), (2000, 0)]),
        ],
    )
    catchment.connect()
    with pytest.raises(ValueError, match="headwater.*J"):
        pyromb.Traveller(catchment).getVector(pyromb.URBS())


def test_partial_or_consumed_traveller_cannot_produce_an_incomplete_pair() -> None:
    catchment = chain(None, None)
    model = pyromb.URBS()
    traveller = pyromb.Traveller(catchment)
    first = traveller.getVector(model)
    with pytest.raises(ValueError, match="fresh Traveller"):
        traveller.getVector(model)
    partial = pyromb.Traveller(catchment)
    partial.next()
    with pytest.raises(ValueError, match="fresh Traveller"):
        partial.getVector(model)
    assert pyromb.Traveller(catchment).getVector(model) == first


def test_urbs(vectors) -> None:
    model = pyromb.URBS()
    builder = pyromb.Builder()
    tr = builder.reach(vectors.reaches)
    tc = builder.confluence(vectors.confluences)
    tb = builder.basin(vectors.centroids, vectors.basins)

    catchment = pyromb.Catchment(tc, tb, tr)
    catchment.connect()
    traveller = pyromb.Traveller(catchment)

    urbs_vector = traveller.getVector(model)
    vec_content, cat_content = model.splitVector(urbs_vector)
    
    assert vec_content
    assert vec_content.startswith("URBS_Model")

    assert cat_content
    assert cat_content.startswith("Index,Name,Area,Imperviousness,IL,CL")