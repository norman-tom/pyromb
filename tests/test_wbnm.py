"""WBNM template generation without running the native solver."""

import pytest

import pyromb
from pyromb.core.attributes.basin import Basin
from pyromb.core.attributes.confluence import Confluence
from pyromb.core.attributes.reach import Reach
from pyromb.models.wbnm import SubArea


def topology(output: str) -> list[list[str]]:
    block = output.split("#####START_TOPOLOGY_BLOCK", 1)[1].split("#####END_TOPOLOGY_BLOCK", 1)[0]
    _, header, *rows = block.splitlines()
    assert int(header.split()[0]) == len(rows)
    return [row.split() for row in rows]


def test_subarea_preserves_basin_attributes() -> None:
    basin = Basin("A", 10.0, 20.0, 1.25, 0.25)
    subarea = SubArea(basin)
    assert subarea.name == basin.name
    assert subarea.coordinates() == basin.coordinates()
    assert subarea.area == basin.area
    assert subarea.fi == subarea.fractionImp == basin.fi


def single_basin(name: str = "A") -> pyromb.Catchment:
    catchment = pyromb.Catchment(
        [Confluence("O", 200.0, 0.0, True)],
        [Basin(name, 0.0, 0.0, 1.25, 0.25)],
        [Reach("R", [(0.0, 0.0), (200.0, 0.0)])],
    )
    catchment.connect()
    return catchment


def test_single_basin_and_repeated_export() -> None:
    catchment = single_basin()
    writer = pyromb.WBNM()
    traveller = pyromb.Traveller(catchment)
    output = traveller.getVector(writer)
    assert topology(output) == [["A", "0.0", "0.0", "200.0", "0.0", "SINK"]]
    with pytest.raises(ValueError, match="fresh Traveller"):
        traveller.getVector(writer)
    assert pyromb.Traveller(catchment).getVector(writer) == output


def test_no_basin_cannot_generate_an_empty_template() -> None:
    catchment = pyromb.Catchment(
        [Confluence("J", 0.0, 0.0), Confluence("O", 200.0, 0.0, True)],
        [],
        [Reach("R", [(0.0, 0.0), (200.0, 0.0)])],
    )
    catchment.connect()
    with pytest.raises(ValueError, match="at least one basin"):
        pyromb.Traveller(catchment).getVector(pyromb.WBNM())


@pytest.mark.parametrize("name", ["SINK", "sink", " SINK ", "A\nB", "A\rB", "A\tB"])
def test_ambiguous_subarea_name_is_rejected(name: str) -> None:
    with pytest.raises(ValueError, match="reserves SINK|control characters"):
        pyromb.Traveller(single_basin(name)).getVector(pyromb.WBNM())


def test_field_width_and_alignment() -> None:
    writer = pyromb.WBNM()
    assert writer._createValueBlock(123) == "         123"
    assert writer._createValueBlock("A") == "A           "
    assert writer._createValueBlock(123456789012) == "123456789012"
    with pytest.raises(ValueError, match="12 characters"):
        writer._createValueBlock(1234567890123)


def test_branched_wbnm_topology(vectors) -> None:
    builder = pyromb.Builder()
    catchment = pyromb.Catchment(
        builder.confluence(vectors.confluences),
        builder.basin(vectors.centroids, vectors.basins),
        builder.reach(vectors.reaches),
    )
    catchment.connect()
    rows = topology(pyromb.Traveller(catchment).getVector(pyromb.WBNM()))
    assert len(rows) == 6
    assert {row[0]: row[-1] for row in rows} == {
        "b1": "b4", "b2": "b4", "b3": "b5", "b4": "b6", "b5": "b6", "b6": "SINK",
    }
