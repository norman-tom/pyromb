import csv
from enum import Enum
from io import StringIO
from numbers import Integral

from ..core.attributes.basin import Basin
from ..core.attributes.confluence import Confluence
from ..core.traveller import Traveller
from ..core.model import Model


class UrbsVectorWriter:
    """Write URBS .vec commands and record the basin index for each rain command."""

    def __init__(self, model_name: str = "URBS_Model") -> None:
        self._storedHydro: list[int] = []
        self._runningHydro: bool = False
        self._stateVector = []
        self._commandVector = []
        self._model_name = model_name
        self.subcatchment_index_map: dict[int, int] = {}
        self._reserved: set[int] = set()
        self._next_index = 1

    def step(self, traveller: Traveller) -> None:
        """ 
        Calculate action to take at current step and generate URBS command.
        
        Parameters
        ----------
        traveller : Traveller
            The traveller for the catchment being built. 
        """
        self._state(traveller)
        if self._stateVector:
            self._control(self._stateVector[-1], traveller)

    def build_vec_file(self, traveller: Traveller) -> str:
        """ 
        Build the URBS .vec file content with header and commands.
            
        Returns:
        -------
        str
            The complete .vec file content with header and commands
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

        # Traverse catchment to generate commands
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
        if (self._runningHydro == False) and (isinstance(traveller._catchment._vertices[i], Basin)):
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

        try:
            if command_code == 1:  # RAIN - Start branch at headwater
                self._generate_rain_command(pos, traveller)

            elif command_code == 2:  # ADD RAIN - Add subcatchment inflow
                self._generate_add_rain_command(pos, traveller)

            elif command_code == 3:  # STORE - Store hydrograph at junction
                self._commandVector.append("STORE.")

            elif command_code == 4:  # GET - Retrieve stored hydrograph
                self._commandVector.append("GET.")

            elif command_code == 5:  # ROUTE - Route without local inflow
                self._generate_route_command(pos, traveller)

            elif command_code in (0, 7):  # PRINT - Output at node, always print at end. 
                self._generate_print_command(pos, traveller)

        except Exception as e:
            e.add_note(f"Generating URBS command {command_code} at vertex {pos}")
            raise

    def _generate_rain_command(self, pos: int, traveller: Traveller) -> None:
        """Generate RAIN command for headwater subcatchment."""
        reach = traveller.getReach(pos)

        # Get or create subcatchment index
        subcatchment_index = self._get_subcatchment_index(pos)
        length_km = reach.length() / 1000

        command = f"RAIN #{subcatchment_index} L={length_km:.3f}"

        # Add slope parameter if available (URBS uses m/m, not %)
        if hasattr(reach, 'slope') and reach.slope is not None:
            slope_mm = reach.slope  # Assume internal format is m/m
            command += f" Sc={slope_mm:.6f}"

        self._commandVector.append(command)

    def _generate_add_rain_command(self, pos: int, traveller: Traveller) -> None:
        """Generate ADD RAIN command for subcatchment."""
        reach = traveller.getReach(pos)

        # Get or create subcatchment index
        subcatchment_index = self._get_subcatchment_index(pos)
        length_km = reach.length() / 1000

        command = f"ADD RAIN #{subcatchment_index} L={length_km:.3f}"

        # Add slope parameter if available (URBS uses m/m, not %)
        if hasattr(reach, 'slope') and reach.slope is not None:
            slope_mm = reach.slope  # Assume internal format is m/m
            command += f" Sc={slope_mm:.6f}"

        self._commandVector.append(command)

    def _generate_route_command(self, pos: int, traveller: Traveller) -> None:
        """Generate ROUTE command for routing without local inflow."""
        reach = traveller.getReach(pos)

        # A confluence has no nominated basin for a THRU reference.
        length_km = reach.length() / 1000

        command = f"ROUTE L={length_km:.3f}"

        # Add slope parameter if available (URBS uses m/m, not %)
        if hasattr(reach, 'slope') and reach.slope is not None:
            slope_mm = reach.slope  # Assume internal format is m/m
            command += f" Sc={slope_mm:.6f}"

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
    """Writes URBS .cat file containing subcatchment data in CSV format.
    """

    def __init__(self) -> None:
        pass

    def build_cat_file(self, traveller: Traveller, subcatchment_index_map: dict[int, int]) -> str:
        """Generate URBS .cat file content with subcatchment data.
        
        Parameters
        ----------
        traveller : Traveller
            The traveller that traversed the catchment.
        subcatchment_index_map : dict
            Map vertex positions to the indices used in the .vec file.
            Rows follow basin input order, which can differ from command order.
            
        Returns:
        -------
        str
            The complete .cat file content in CSV format
        """
        csv_output = StringIO()
        writer = csv.writer(csv_output)

        # Write header - URBS .cat file format
        writer.writerow(['Index', 'Name', 'Area', 'Imperviousness', 'IL', 'CL'])

        # Extract and write subcatchment data
        subcatchments = self._extract_subcatchments(traveller)

        for subcatchment in subcatchments:
            pos = subcatchment['position']
            basin = subcatchment['basin']

            index = subcatchment_index_map[pos]
            name = basin.name if hasattr(basin, 'name') else f"Sub_{index}"
            area = basin.area if hasattr(basin, 'area') else 0.0
            imperviousness = basin.fi if hasattr(basin, 'fi') else 0.0
            il = basin.il if hasattr(basin, 'il') else 0.0  # Initial Loss
            cl = basin.cl if hasattr(basin, 'cl') else 2.5  # Continuing Loss (default)

            writer.writerow([index, name, area, imperviousness, il, cl])

        return csv_output.getvalue()

    def _extract_subcatchments(self, traveller: Traveller) -> list:
        """Extract all basin subcatchments from the catchment."""
        subcatchments = []

        for i, vertex in enumerate(traveller._catchment._vertices):
            if isinstance(vertex, Basin):
                subcatchments.append({
                    'position': i,
                    'basin': vertex
                })

        return subcatchments


class URBS(Model):
    """Create URBS model files for input to the URBS runoff routing model.
    
    Use splitVector to separate the .vec and .cat contents.

    - Converts reach lengths from metres to kilometres
    - Uses text-based commands instead of numeric codes
    - Writes slopes in m/m when supplied
    - Implements depth-first traversal logic for URBS command generation
    """

    class Header(Enum):
        CONTROL = "[[CONTROL]]",
        CATCHMENT = "[[CATCHMENT]]"

    def __init__(self, model_name: str = "URBS_Model"):
        self.model_name = model_name

    def getVector(self, traveller: Traveller) -> str:
        """Generate the URBS control and catchment content.
        
        Parameters
        ----------
        traveller : Traveller
            A fresh traveller at the outlet of a connected catchment.
            
        Returns:
        -------
        str
            The .vec and .cat contents combined in one string.

        Raises
        ------
        ValueError
            If traversal has started, a headwater is a confluence, or
            explicit basin indices are not unique positive integers.

        Notes
        -----
        RAIN and ADD RAIN share indices with the corresponding .cat rows.
        Explicit indices are reserved first. Unnumbered basins receive the
        lowest available positive integer in rain-command order.
        """

        if traveller.position() != traveller.getStart() or traveller._colour.any():
            raise ValueError("URBS export requires a fresh Traveller")

        # Create writers
        vector_writer = UrbsVectorWriter(self.model_name)
        cat_writer = UrbsCatWriter()

        # Generate control string
        traveller.next()
        vec_content = vector_writer.build_vec_file(traveller)

        # Generate catchment string
        cat_content = cat_writer.build_cat_file(traveller, vector_writer.subcatchment_index_map)

        # return both as a concatenated string to keep interface consistent, will split later.
        return f"{URBS.Header.CONTROL.value}\n{vec_content}\n{URBS.Header.CATCHMENT.value}\n{cat_content}"
    
    def splitVector(self, vector: str) -> tuple[str, str]:
        """
        Split the generated vector into a control string and catchment definition string. 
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