"""Write paired URBS commands and catchment attributes for a connected network."""

import csv
from enum import Enum
from io import StringIO
from numbers import Integral

from ..core.attributes.basin import Basin
from ..core.attributes.confluence import Confluence
from ..core.model import Model
from ..core.traveller import Traveller


class UrbsVectorWriter:
    """Write URBS .vec file commands during a depth-first traversal.

    The subcatchment_index_map links each basin's vertex position to the
    index used by its RAIN or ADD RAIN command and its .cat row.
    """

    def __init__(self, model_name: str = "URBS_Model") -> None:
        """Start a single export with no basin indices assigned."""
        self._storedHydro: list[int] = []
        self._runningHydro: bool = False
        self._stateVector = []
        self._commandVector = []
        self._model_name = model_name
        self.subcatchment_index_map: dict[int, int] = {}
        self._reserved: set[int] = set()
        self._next_index = 1

    def step(self, traveller: Traveller) -> None:
        """Determine the action for the current step and generate the URBS command.

        Parameters
        ----------
        traveller : Traveller
            The traveller for the catchment being built.
        """
        self._state(traveller)
        if self._stateVector:
            self._control(self._stateVector[-1], traveller)

    def build_vec_file(self, traveller: Traveller) -> str:
        """Build the URBS .vec file content with its header and commands.

        Parameters
        ----------
        traveller : Traveller
            The traveller advanced from the outlet to the first headwater.

        Returns
        -------
        str
            The complete .vec file content, including the .cat file reference.

        Raises
        ------
        ValueError
            If a headwater is a confluence or an explicit basin index is
            invalid or duplicated.
        """
        # Reserve even those explicit indices whose basins are visited last.
        for pos, node in enumerate(traveller._catchment._vertices):
            if isinstance(node, Confluence) and not traveller.up(pos):
                raise ValueError(f"URBS requires a basin at each headwater, found confluence {node.name!r}")
            if not isinstance(node, Basin):
                continue
            index = getattr(node, "index", None)
            if index is None:
                continue
            if isinstance(index, bool) or not isinstance(index, Integral) or index < 1:
                raise ValueError(f"URBS basin {node.name!r} requires a positive integer index")
            if index in self._reserved:
                raise ValueError(f"Duplicate URBS basin index {index} at {node.name!r}")
            self._reserved.add(int(index))
            self.subcatchment_index_map[pos] = int(index)

        while traveller._pos != traveller._endSentinel:
            self.step(traveller)

        # Generate control vector.
        vec_content = f"{self._model_name}\n"
        vec_content += "MODEL: SPLIT\n"
        vec_content += "USES: L CS U\n"
        vec_content += "DEFAULT PARAMETERS: alpha = 0.5 m = 0.8 beta = 3 n = 1.0 x = 0.25\n"
        vec_content += f"CATCHMENT DATA FILE = {self._model_name}.cat\n"

        for command in self._commandVector:
            vec_content += f"{command}\n"

        vec_content += "END OF CATCHMENT DATA.\n"
        return vec_content

    def _state(self, traveller: Traveller) -> None:
        """Store the current state of the traveller and determine URBS command.

        URBS Command Logic:
        - RAIN: Start hydrograph at headwater subcatchment
        - ADD RAIN: Add subcatchment inflow to running hydrograph
        - STORE: Save hydrograph at junction before processing tributary
        - GET: Retrieve stored hydrograph and combine with tributary flow
        - ROUTE: Route through reach without local inflow
        - PRINT: Output results at designated nodes

        Parameters
        ----------
        traveller : Traveller
            The traveller traversing this catchment.
        """
        i = traveller._pos
        up = traveller.top(i)

        if i == traveller._endSentinel:
            ret = (0, i)  # End of traversal
        if not self._runningHydro and isinstance(traveller._catchment._vertices[i], Basin):
            # Start of new branch - use RAIN command
            self._runningHydro = True
            traveller.next()
            ret = (1, i)  # RAIN
        elif (self._storedHydro) and (self._storedHydro[-1] == i) and (self._runningHydro):
            # Retrieve stored hydrograph - use GET command
            self._storedHydro.pop()
            ret = (4, i)  # GET
        elif (self._runningHydro) and (isinstance(traveller._catchment._vertices[i], Basin)) and (up == i):
            # Add subcatchment to running hydrograph - use ADD RAIN command
            traveller.next()
            ret = (2, i)  # ADD RAIN
        elif (self._runningHydro) and (up != i):
            # Junction with tributary - use STORE command
            self._storedHydro.append(i)
            self._runningHydro = False
            traveller.next()
            ret = (3, i)  # STORE
        elif (self._runningHydro) and (isinstance(traveller._catchment._vertices[i], Confluence)) and (up == i):
            # Route without local inflow - use ROUTE command
            traveller.next()
            if traveller._pos == traveller._endSentinel:
                ret = (0, i)  # If there is no DS reach, its the end.
            else:
                ret = (5, i)  # otherwise ROUTE
        else:
            # Default case
            traveller.next()
            ret = (0, i)

        self._stateVector.append(ret)

    def _control(self, code: tuple, traveller: Traveller) -> None:
        """Generate URBS text commands based on traversal state.

        Parameters
        ----------
        code : tuple
            Command code tuple: [0] = command type, [1] = position
        traveller : Traveller
            The traveller traversing this catchment.
        """
        command_code, pos = code

        if command_code in (1, 2):
            action = "RAIN" if command_code == 1 else "ADD RAIN"
            self._reach_command(f"{action} #{self._get_subcatchment_index(pos)}", pos, traveller)
        elif command_code == 3:
            self._commandVector.append("STORE.")
        elif command_code == 4:
            self._commandVector.append("GET.")
        elif command_code == 5:
            # A confluence has no nominated basin from which to inherit THRU properties.
            self._reach_command("ROUTE", pos, traveller)
        elif command_code in (0, 7):
            self._generate_print_command(pos, traveller)

    def _reach_command(self, action: str, pos: int, traveller: Traveller) -> None:
        """Append a rain or routing command with reach length in km and slope in m/m."""
        reach = traveller.getReach(pos)
        command = f"{action} L={reach.length() / 1000:.3f}"
        if reach.slope is not None:
            command += f" Sc={reach.slope:.6f}"
        self._commandVector.append(command)

    def _generate_print_command(self, pos: int, traveller: Traveller) -> None:
        """Generate PRINT command for output nodes."""
        node = traveller.getNode(pos)
        node_name = node.name if hasattr(node, 'name') else f"Node_{pos}"
        self._commandVector.append(f"PRINT. {node_name}")

    def _get_subcatchment_index(self, pos: int) -> int:
        """Assign unnumbered basins in rain-command order, skipping explicit IDs."""
        if pos not in self.subcatchment_index_map:
            while self._next_index in self._reserved:
                self._next_index += 1
            self.subcatchment_index_map[pos] = self._next_index
            self._next_index += 1
        return self.subcatchment_index_map[pos]


class UrbsCatWriter:
    """Write the URBS .cat file containing subcatchment data in CSV format."""

    def build_cat_file(self, traveller: Traveller, subcatchment_index_map: dict[int, int]) -> str:
        """Generate URBS .cat file content with subcatchment data.

        Parameters
        ----------
        traveller : Traveller
            The traveller that traversed the catchment.
        subcatchment_index_map : dict[int, int]
            Mapping from vertex positions to subcatchment indices produced
            by the .vec writer for the same catchment.

        Returns
        -------
        str
            The complete .cat file content in CSV format. Rows follow basin
            input order and match rain commands by index, not row number.
        """
        csv_output = StringIO()
        writer = csv.writer(csv_output)
        writer.writerow(["Index", "Name", "Area", "Imperviousness", "IL", "CL"])

        for pos, basin in enumerate(traveller._catchment._vertices):
            if not isinstance(basin, Basin):
                continue
            index = subcatchment_index_map[pos]
            il = getattr(basin, "il", 0.0)
            cl = getattr(basin, "cl", 2.5)
            writer.writerow([index, basin.name, basin.area, basin.fi, il, cl])

        return csv_output.getvalue()


class URBS(Model):
    """Create URBS model files for input to the URBS runoff routing model.

    A depth-first traversal generates the text commands for the .vec file.
    Reach lengths are converted from metres to kilometres. Slopes, when
    supplied, are written in m/m. The .cat file contains the corresponding
    subcatchment data in CSV format.

    Parameters
    ----------
    model_name : str, optional
        Model title and base name of the referenced .cat file. Defaults to
        URBS_Model.
    """

    class Header(Enum):
        """Delimit the two files in the combined model string."""

        CONTROL = "[[CONTROL]]",
        CATCHMENT = "[[CATCHMENT]]"

    def __init__(self, model_name: str = "URBS_Model") -> None:
        """Use the same model name for the title and referenced catchment file."""
        self.model_name = model_name

    def getVector(self, traveller: Traveller) -> str:
        """Generate the URBS control and catchment content.

        Each RAIN or ADD RAIN command shares its index with the corresponding
        .cat row. Explicit basin indices are reserved before traversal.
        Unnumbered basins receive the lowest available positive integer in
        rain-command order.

        Parameters
        ----------
        traveller : Traveller
            A fresh traveller at the outlet of a connected catchment.
            Create a new traveller for each export.

        Returns
        -------
        str
            The .vec and .cat contents combined in one string. Use
            splitVector to separate the two sections.

        Raises
        ------
        ValueError
            If traversal has already started, a headwater is a confluence,
            or explicit basin indices are not unique positive integers.
        """
        if traveller.position() != traveller.getStart() or traveller._colour.any():
            raise ValueError("URBS export requires a fresh Traveller")

        vector_writer = UrbsVectorWriter(self.model_name)
        traveller.next()
        vec_content = vector_writer.build_vec_file(traveller)
        cat_content = UrbsCatWriter().build_cat_file(traveller, vector_writer.subcatchment_index_map)
        return f"{URBS.Header.CONTROL.value}\n{vec_content}\n{URBS.Header.CATCHMENT.value}\n{cat_content}"

    def splitVector(self, vector: str) -> tuple[str, str]:
        """Split the generated vector into control and catchment definition strings.

        Parameters
        ----------
        vector : str
            The combined string returned by getVector.

        Returns
        -------
        tuple[str, str]
            The .vec control text followed by the .cat subcatchment data.
        """
        control_line_idx = 0
        catchment_line_idx = 0
        lines = vector.splitlines()
        for i, line in enumerate(lines):
            match line:
                case URBS.Header.CONTROL.value:
                    control_line_idx = i
                case URBS.Header.CATCHMENT.value:
                    catchment_line_idx = i
                case _:
                    continue

        control_content = "\n".join(lines[control_line_idx+1: catchment_line_idx])
        catchment_content = "\n".join(lines[catchment_line_idx+1:])

        return control_content.strip('\n'), catchment_content.strip('\n')
