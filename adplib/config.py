
import os, yaml, sys
from pathlib import Path

# Logger:
from adplib.logger import Initial_Logger, Logger
ilogger = Initial_Logger()


def load_run_parameters(adpalmap_config, args):
    """Capture the required parameter files before downloads or dataset processing.

    The returned dictionaries contain source paths, text, and parsed values.
    Workers receive these snapshots and create their own mutable parameter copies.
    """
    from adplib.sofia.sopar import SoPar
    from adplib.sip.sipargs import SiPar

    logger = Logger.get_logger()
    run_parameters = {"sofia": {}, "sip": None}

    if adpalmap_config.enable_sofia or adpalmap_config.enable_group:
        modes = ("absorption", "emission") if adpalmap_config.run_mode == "both" else (
            adpalmap_config.run_mode,
        )
        source_files = {}
        for mode in modes:
            file_path = (
                adpalmap_config.sofia_abs_file
                if mode == "absorption" else adpalmap_config.sofia_emi_file
            )
            source_path = SoPar.resolve_parameter_path(file_path)
            source_key = source_path.resolve()
            if source_key not in source_files:
                source_files[source_key] = SoPar.load_parameters(source_path)
            run_parameters["sofia"][mode] = source_files[source_key]

    if adpalmap_config.enable_sip or adpalmap_config.enable_group:
        # Group-only runs currently do not apply SIP command-line overrides.
        sargs = args.sip_args if adpalmap_config.enable_sip else None
        run_parameters["sip"] = SiPar.load_parameters(adpalmap_config.sip_par_file, sargs)

    if run_parameters["sofia"] or run_parameters["sip"] is not None:
        logger.info(
            "Required parameter files have been captured in memory for this execution. "
            "Changes to those files will apply to subsequent executions. "
            "Dataset-specific checks and external-tool validation are still pending."
        )
    return run_parameters


def parse_single_dataset(data_set, id):
    """
    Parse a single dataset entry from a string, list, or nested string list.
    """

    files = []
    no_valid_entries = ['""',"''",'none','None','null','Null', '']
    
    # If string
    if isinstance(data_set, str):

        parts = [p.strip() for p in data_set.replace(',', ' ').split() if p.strip()]
        parts = [part if part not in no_valid_entries else '' for part in parts]
      

        files.extend(parts)

    # If list
    elif isinstance(data_set, list):
        
        for item in data_set:
            if isinstance(item, str):
                parts = [p.strip() for p in item.replace(',', ' ').split() if p.strip()]
                parts = [part if part not in no_valid_entries else '' for part in parts]

                
                if parts:
                    for part in parts: 
                        if part:
                            files.append(part)
                        else:
                            files.append('')
                else:
                    files.append('')
            elif item is None:
                files.append("")
            else:
                files.append(str(item).strip())

    else:
        raise ValueError(
            f"Not valid format for the set '{id}': {data_set} (type {type(data_set)})"
        )
    
    # Common validations.
    if not files:
        raise ValueError(f"No files were provided in the set: '{id}'")

    # Maximum limit of 4 files
    files = files[:4]  
    while len(files) < 4:
        files.append("")

    if not files[0]:
        raise ValueError(f"The data file cannot be empty at input '{id}'")

    expanded_files = []
    for file_path in files:
        if file_path and file_path != "":  # Expand only when not empty.
            expanded_files.append(os.path.expanduser(file_path))
        else:
            expanded_files.append(file_path)
    
    return expanded_files
    

def validate_fits_files(data_set_list, id_list):
    """
    Check existing FITS inputs (.fits.gz also allowed for PB/masks). Return the same
    list with each element converted to a Path object.
    """
    data_set_list_path = []
    for id, data_set in zip(id_list, data_set_list):
        new_dataset = []
        for index, file in enumerate(data_set):
            if file:  
                # Make sure the path is expanded.
                expanded_file = os.path.expanduser(file) if isinstance(file, str) else file
                
                extensions = (".fits", ".fits.gz") if index in (1, 2) else (".fits",)
                if not str(expanded_file).endswith(extensions):
                    raise ValueError(
                        f"Input file '{expanded_file}' is not a FITS file. "
                    )
                elif not os.path.isfile(expanded_file):
                    raise FileNotFoundError(
                        f"Input file '{expanded_file}' not found. Dataset: {id}"
                    )
                else:
                    new_dataset.append(Path(expanded_file))
            else:
                new_dataset.append("") 
                
        while len(new_dataset) < 4:
            new_dataset.append("")
        data_set_list_path.append(tuple(new_dataset))
       
    return data_set_list_path


class Config(dict):
    r""" Configuration class for ADP ALMA Pipeline.
    
    This class is a singleton, that is, it always returns the same instance of the class.
    """

    #Configure as a singleton 

    _instance = None
    _configured = False
    
    #This turn Config class into a singleton
    def __new__(cls, *args, **kwargs):
        """ returns always the same instance of the class. """
        if Config._instance is None:
            Config._instance =  super().__new__(cls)
            Config._configured = False
        return Config._instance


    def __init__(self, config_path=None, config_par=None, reconfigure=False, **kwargs):
        """
        Load a complete configuration or reuse the configured singleton.

        After a successful load, calls without reconfigure=True return the
        current configuration without rereading files or applying overrides.
        Reconfiguration validates fresh values before replacing the contents
        of the same object. If it fails, the previous configuration is retained.

        Parameters
        ----------
        config_path : str or pathlib.Path, optional
            Complete YAML configuration. If omitted on a load, use the package default.
        config_par : dict, optional
            Overrides applied to the selected YAML before validation.
        reconfigure : bool, default False
            Reload and replace the configuration, preserving the instance identity.
            Required parameters must be present in the new configuration; they
            are not inherited from the previous one.
        """

        if Config._configured and not reconfigure:
            return

        # Bypass the singleton constructor to validate an independent candidate.
        # Loading directly into self would mix old and new parameters on failure.
        candidate = dict.__new__(type(self))
        dict.__init__(candidate, **kwargs)
        candidate.__dict__ = candidate
        candidate.configure(config_path=config_path, config_par=config_par, **kwargs)
        candidate.check_config_par()
        candidate.input_logic()
        candidate.init_directory()

        # Commit only after loading, validation and directory setup have succeeded.
        # Keep existing references and attribute/dictionary access synchronized.
        self.__dict__ = self
        self.clear()
        self.update(candidate)
        Config._configured = True


    def configure(self, config_path=None, config_par=None, **kwargs):
        """
        Load the ESPADA configuration file and apply CLI parameter overrides.

        Parameters
        ----------
        config_path : str or pathlib.Path, optional
            Path to the master configuration file. If omitted, the package default is used.
        config_par : dict, optional
            Configuration overrides passed from -cp|--config-parameter.
        **kwargs
            Additional initialization values stored by the constructor.
        """

        if config_path is None:
            
            script_dir = Path(__file__).parent
            config_path = script_dir/ "config.yaml"
            self.config_path = config_path

            if not config_path.exists():
                raise FileNotFoundError(
                    f"Config default file {config_path} not found in the directory the"
                    " main script directory. Please specify a valid directory via the '-c/--config_file'"
                    f" <path_to_configuration_file> argument or download the default {config_path} file"
                    " included at https://github.com/Borjamomo96/ESPADA"
                )
            else:
                ilogger.info(f"The file in {config_path} have been loaded successfully")
                   
        elif config_path is not None:
            
            self.config_path = Path(config_path)

            if not self.config_path.exists():
                raise FileNotFoundError(f"Config file {self.config_path} not found.")
            else:
                ilogger.info(f"The file in {self.config_path} have been loaded successfully")

        else:
            
            raise FileNotFoundError(f"Something with the config_path or the config file went wrong")
            
        with open(config_path, 'r') as f:
            config_dict = yaml.safe_load(f)
        
        # Initialize direct values from config.yaml. Future in-program updates are not considered here.
        for k, v in config_dict.items():
            setattr(self, k, v)

        if config_par:
            non_overridable = ['input_data_set']
            for key, value in config_par.items():
                if key in non_overridable:
                    raise ValueError(f"Cannot override '{key}' from command line.")
                elif hasattr(self, key):
                    setattr(self, key, value)
                else:
                    raise ValueError(
                        f"Unknown config parameter '{key}' in -cp|--config-parameter argument."
                    )


    def init_directory(self):
        """
        Resolve and create the output directory for the current run.
        """

        if self.output_dir is None:
            #script_dir = Path(__file__).parent.parent
            script_dir = Path.cwd()
            self.output_dir = script_dir / "espada_run"
        else:
            self.output_dir = Path(self.output_dir).expanduser().resolve()
        
        self.output_dir.mkdir(parents=True, exist_ok=True)   


    def check_config_par(self):
        """
        Validate the attributes for the Config class readed from the configuration file.

        """
        # Parameters and values allowed
        expected_types = {
            'make_report': bool,
            'verbose': bool,
            'num_cores': int | None,
            'output_dir': str | None,
            'input_data_set': str | list | dict | None,
            'input_file': str | None,
            'clear_logs': bool,
            'log_file': str | None,
            'enable_tap_service': bool,
            'download_par_file': str | None,
            'enable_sofia': bool,
            'run_mode': str,
            'use_mask': bool,
            'abs_flag_cube': bool,
            'auto_setup': bool,
            'sofia_abs_file': str | None,
            'sofia_emi_file': str | None,
            'enable_sip': bool,
            'sip_par_file': str | None,
            'enable_group': bool,
            'overlap_mode': str,
            'overlap_threshold': int | float
        }

        # Required parameters, up to date
        required_params = list(expected_types.keys())

        # Check the required parameters
        missing_params = [param for param in required_params if not hasattr(self, param)]
        if missing_params:
            param_list = ", ".join(missing_params)
            plural = "s are" if len(missing_params) > 1 else " is"
            raise ValueError(
                f"The following required parameter{plural} missing in "
                f"'{self.config_path.name}': {param_list}"
            )

        # bool is a subclass of int, but is not a valid core count.
        if isinstance(self.num_cores, bool):
            raise ValueError(
                "The parameter 'num_cores' must be an integer or None; "
                f"boolean values are not allowed. Value provided: {self.num_cores!r}."
            )

        if isinstance(self.num_cores, int) and self.num_cores < 1:
            raise ValueError(
                "The parameter 'num_cores' must be greater than or equal to 1 "
                f"or None. Value provided: {self.num_cores!r}."
            )

        # Grouping settings require explicit values, even when grouping is disabled.
        if self.overlap_mode not in ('flux', 'absflux', 'area'):
            raise ValueError(
                "The parameter 'overlap_mode' must be one of: flux, absflux, area; "
                f"it cannot be blank. Value provided: {self.overlap_mode!r}."
            )

        if (
            isinstance(self.overlap_threshold, bool)
            or not isinstance(self.overlap_threshold, (int, float))
            or not 0 <= self.overlap_threshold <= 1
        ):
            raise ValueError(
                "The parameter 'overlap_threshold' must be a number between 0 and 1 "
                "(inclusive); it cannot be blank. "
                f"Value provided: {self.overlap_threshold!r}."
            )

        # Check the (type)
        for param, expected_type in expected_types.items():
            if hasattr(self, param):
                value = getattr(self, param)
                if not isinstance(value, expected_type):
                    
                    raise ValueError(
                        f"The parameter '{param}' file must be of "
                        f"type {expected_type}, but is of type {type(value)}."
                    )


        # Check for 'run_mode'.
        # Allowed values for this parameters
        valid_values = {
            'run_mode': ['emission', 'absorption', 'both'],
        }
        for param, valid_values_list in valid_values.items():
            if hasattr(self, param):
                value = getattr(self, param)
                
                if value not in valid_values_list:
                    raise ValueError(
                        f"The parameter '{param}' must have one of the following values:" 
                        f" {valid_values_list}. Value provided: '{value}'."
                    )
                
        # Detect and manage of the unexpected parameters
        internal_attributes = ['config_path'] # Parameters created inside the class
        all_params = set(self.__dict__.keys())  # All the atributes in the instance
        allowed_params = set(expected_types.keys())  # Expected parameters
        allowed_params.update(internal_attributes)
        unexpected_params = all_params - allowed_params  # Unexpected parameters

        for param in unexpected_params:
            raise ValueError(
                f"Unexpected parameter '{param}' found in config.yaml."
            )
            #delattr(self, param)         


    def input_logic(self):

        """
        Validate the logic for the parameters readed from the configuration file.

        """ 
        
        if self.enable_tap_service and self.input_data_set and self.input_file:

            raise ValueError(
                "Error in 'config.yaml': 'enable_tap_service', 'input_data_set' and 'input_file'"
                "cannot be set simultaneously. Set 'enable_tap_service' to False or leave either"
                "'input_data_set' or 'input_file' blank."
            )
        
        elif self.enable_tap_service and self.input_data_set:

            raise ValueError(
                "Error in 'config.yaml': 'enable_tap_service' and 'input_data_set' "
                "cannot be set simultaneously. Set 'enable_tap_service' to False or leave"
                "'input_data_set' blank."
            )
        
        elif self.enable_tap_service and self.input_file:

            raise ValueError(
                "Error in 'config.yaml': 'enable_tap_service' and 'input_file' "
                "cannot be set simultaneously. Set 'enable_tap_service' to False or leave"
                "'input_file' blank."
            )
        
        elif not self.enable_tap_service and not self.input_data_set and not self.input_file:

            raise ValueError(
                "Error in 'config.yaml': None of the parameters 'enable_tap_service', "
                "'input_data_set' or 'input_file' has been set. At least one must be set."
            )
            
        elif not self.enable_tap_service: 

            if self.input_data_set and self.input_file:
                raise ValueError(
                    "Error in 'config.yaml': 'input_data_set' and 'input_file'"
                    "cannot be set simultaneously. Leave 'input_data_set' or 'input_file'"
                    " blank"
                )
            
            elif not self.input_file:
                self.parse_input_data_set()
            
            elif not self.input_data_set:
                self.parse_input_file()
                   

    def parse_input_data_set(self):
        """
        Parse and validate datasets provided directly in input_data_set.
        """

        data_type = type(self.input_data_set).__name__
        data_set_list = []

        # Case 1: dict. Handle each value as a list or string dataset.
        if data_type == "dict":
            for id, data_set in self.input_data_set.items():
                parsed_files = parse_single_dataset(data_set, id=id)
                data_set_list.append(parsed_files)
                
            self.input_data_set = validate_fits_files(data_set_list, self.input_data_set.keys())

        # Case 2: list or str.
        elif data_type in ["list", "str"]:
            parsed_files = parse_single_dataset(self.input_data_set, id="0")
            data_set_list.append(parsed_files)
            
            self.input_data_set = validate_fits_files(data_set_list, id_list="0")

        else:
            raise ValueError(
                f"Not valid format: {self.input_data_set} (type {type(data_type)})"
            )
  
    
    def parse_input_file(self):
        """
        Parse and validate datasets listed in input_file.
        """

        input_file_path = Path(self.input_file)

        if input_file_path.suffix.lower() not in [".txt", ".lst", ".dat"]:
            raise ValueError(
                f"The input file must be text (.txt, .lst, .dat)"
            )
        
        if not input_file_path.exists():
            raise FileNotFoundError(
                f"Input file '{input_file_path}' not found"
            )
        
        # Check whether the file can be read.
        try:
            with open(input_file_path, "r") as f:
                pass  # Only verify that it can be opened.
        except IOError as e:
            raise IOError(
                f"Cannot read input file '{input_file_path}': {str(e)}"
            )
        
        data_set_dict = {}
        
        with open(input_file_path, 'r') as f:
            for line in f:
                line = line.strip()
                
                # Ignore empty lines and comments.
                if not line or line.startswith('#'):
                    continue
                    
                if ':' not in line:
                    raise ValueError(
                        f"Invalid format on line: {line}.The format must be key : files" 
                    )
                    
                key_part, value_part = line.split(':', 1)
                key = key_part.strip()
                value = value_part.strip()
                
                try:
                    parsed_files = parse_single_dataset(value, id=key)
                    data_set_dict[key] = parsed_files
                except ValueError as e:
                    raise ValueError(
                        f"Error on line '{line}': {str(e)}"
                    )
        
        data_set_list = list(data_set_dict.values())
        id_list = list(data_set_dict.keys())
    
        self.input_data_set = validate_fits_files(data_set_list, id_list)
            
