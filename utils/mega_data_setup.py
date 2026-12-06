#!/usr/bin/python3
from __future__ import print_function
import gzip, json, requests, os, threading, time, urllib3, zlib
import orjson
from requests.adapters import HTTPAdapter
from datetime import datetime
from tenacity import retry, stop_after_attempt, retry_if_exception_type
from utils import forever
from utils.api_requests import (
    get_forever_itemnames,
    send_discord_message,
    get_itemnames,
    get_ilvl_items,
    send_embed_discord,
    get_pet_names_backup,
    get_petnames,
    get_update_timers_backup,
    get_raidbots_equippable_items,
    get_raidbots_item_curves,
    get_raidbots_item_squish_era,
)
from utils.bonus_ids import get_bonus_id_sets, get_bonus_ids
from utils.helpers import get_wow_russian_realm_ids
from collections import defaultdict


class MegaData:
    def __init__(
        self,
        path_to_data_files=None,
        path_to_desired_items=None,
        path_to_desired_pets=None,
        path_to_desired_ilvl_items=None,
        path_to_desired_ilvl_list=None,
        path_to_desired_pet_ilvl_list=None,
    ):
        # the raw file users can write their input into
        if path_to_data_files == None:
            raw_mega_data = json.load(open("AzerothAuctionAssassinData/mega_data.json"))
        else:
            raw_mega_data = json.load(open(path_to_data_files))

        # set optional env vars
        self.THREADS = self.__set_mega_vars("MEGA_THREADS", raw_mega_data)
        self.SCAN_TIME_MIN = self.__set_mega_vars("SCAN_TIME_MIN", raw_mega_data)
        self.SCAN_TIME_MAX = self.__set_mega_vars("SCAN_TIME_MAX", raw_mega_data)
        self.REFRESH_ALERTS = self.__set_mega_vars("REFRESH_ALERTS", raw_mega_data)
        self.SHOW_BIDPRICES = self.__set_mega_vars("SHOW_BID_PRICES", raw_mega_data)
        self.EXTRA_ALERTS = self.__set_mega_vars("EXTRA_ALERTS", raw_mega_data)
        self.NO_RUSSIAN_REALMS = self.__set_mega_vars(
            "NO_RUSSIAN_REALMS", raw_mega_data
        )
        self.USE_POST_MIDNIGHT_ILVL = self.__set_mega_vars(
            "USE_POST_MIDNIGHT_ILVL", raw_mega_data
        )
        self.DEBUG = self.__set_mega_vars("DEBUG", raw_mega_data)
        self.NO_LINKS = self.__set_mega_vars("NO_LINKS", raw_mega_data)
        self.TOKEN_PRICE = self.__set_mega_vars("TOKEN_PRICE", raw_mega_data)

        # set required env vars
        self.WOW_CLIENT_ID = self.__set_mega_vars("WOW_CLIENT_ID", raw_mega_data, True)
        self.WOW_CLIENT_SECRET = self.__set_mega_vars(
            "WOW_CLIENT_SECRET", raw_mega_data, True
        )
        self.WEBHOOK_URL = self.__set_mega_vars("MEGA_WEBHOOK_URL", raw_mega_data, True)
        self.REGION = self.__set_mega_vars("WOW_REGION", raw_mega_data, True)
        self.IS_FOREVER = forever.is_forever(self.REGION)
        self.forever_failures = {}
        self.forever_last_attempt = {}

        # classic regions dont have undermine exchange
        if self.IS_FOREVER or "CLASSIC" in self.REGION:
            self.WOWHEAD_LINK = True
            self.FACTION = self.__set_mega_vars("FACTION", raw_mega_data)
        else:
            self.WOWHEAD_LINK = self.__set_mega_vars("WOWHEAD_LINK", raw_mega_data)
            self.FACTION = "all"

        self.WOW_SERVER_NAMES = self.__set_realm_names()
        # set access token for wow api
        self.access_token_creation_unix_time = 0
        self.access_token = self.check_access_token()

        # setup items to snipe
        self.DESIRED_ITEMS = self.__set_desired_items(
            "desired_items", path_to_desired_items
        )
        if self.IS_FOREVER:
            self.DESIRED_PETS = {}
            self.DESIRED_ILVL_ITEMS, self.min_ilvl = {}, 100000
            self.DESIRED_ILVL_LIST = []
            self.DESIRED_PET_ILVL_LIST = []
        else:
            self.DESIRED_PETS = self.__set_desired_items(
                "desired_pets", path_to_desired_pets
            )

            # this should be depreciated now
            self.DESIRED_ILVL_ITEMS, self.min_ilvl = {}, 100000
            # this should be depreciated now

            self.DESIRED_ILVL_LIST = self.__set_desired_ilvl_list(
                path_to_desired_ilvl_list
            )
            self.DESIRED_PET_ILVL_LIST = self.__set_desired_pet_ilvl_list(
                path_to_desired_pet_ilvl_list
            )
        self.__validate_snipe_lists()

        ## should do this here and only get the names of desired items to limit data
        # get name dictionaries
        self.ITEM_NAMES = self.__set_item_names()
        self.PET_NAMES = {}
        self.socket_ids, self.leech_ids, self.avoidance_ids, self.speed_ids = (
            set(),
            set(),
            set(),
            set(),
        )
        self.ilvl_addition = {}
        if not self.IS_FOREVER:
            try:
                self.PET_NAMES = get_petnames(self.access_token)
            except Exception as ex:
                # it's better to avoid using saddlebag apis if possible
                print(
                    f"Error getting pet names from blizzard api, using backup method: {ex}"
                )
                self.PET_NAMES = get_pet_names_backup()

            # get static lists of ALL bonus id values from raidbots, note this is the index for all ilvl gear
            (
                self.socket_ids,
                self.leech_ids,
                self.avoidance_ids,
                self.speed_ids,
                self.ilvl_addition,
                # self.ilvl_base,
            ) = get_bonus_id_sets()

        self.bonuses_by_id = {}
        self.equippable_items = {}
        self.item_curves = {}
        self.item_squish_era = {}
        if self.USE_POST_MIDNIGHT_ILVL and not self.IS_FOREVER:
            bonus_data = get_bonus_ids()
            self.bonuses_by_id = bonus_data.get("bonuses_by_id", {})
            self.equippable_items = get_raidbots_equippable_items()
            self.item_curves = get_raidbots_item_curves()
            self.item_squish_era = get_raidbots_item_squish_era()

        # get item names from desired ilvl entries
        self.DESIRED_ILVL_NAMES = {}
        if len(self.DESIRED_ILVL_ITEMS) > 0:
            for k, v in self.DESIRED_ILVL_ITEMS["item_names"].items():
                self.DESIRED_ILVL_NAMES[k] = v

        for desired_ilvl_item in self.DESIRED_ILVL_LIST:
            for k, v in desired_ilvl_item["item_names"].items():
                self.DESIRED_ILVL_NAMES[k] = v

        # get upload times once from api and then we get it dynamically from each scan
        self.upload_timers = {}
        # one keep-alive pool for every scan thread: a fresh requests.get pays a
        # TLS handshake and CA-bundle load per poll
        self.session = requests.Session()
        pool = max(int(self.THREADS or 0), 10) + 4
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=pool)
        self.session.mount("https://", adapter)
        # Blizzard allows 100 requests/s per client and 429s bursts below that;
        # keep-alive polls from 48 threads arrive in bursts, so pace well under it
        self.request_interval = 1 / 50
        self.next_request_at = 0.0
        self.rate_lock = threading.Lock()
        # what parse_dump keeps: every listing the alert checks could match
        self.parse_lock = threading.Lock()
        self.wanted_items = set(self.DESIRED_ITEMS)
        for ilvl_rule in self.DESIRED_ILVL_LIST:
            self.wanted_items |= set(ilvl_rule["item_ids"])
        self.wanted_pets = set(self.DESIRED_PETS) | {
            pet["petID"] for pet in self.DESIRED_PET_ILVL_LIST
        }
        # # no longer need this it works better without using upload timers from the api
        # self.upload_timers = get_update_timers_backup(self.REGION, self.NO_RUSSIAN_REALMS)

    #### VARIABLE RELATED FUNCTIONS ####
    @staticmethod
    def __set_mega_vars(var_name, raw_mega_data, required=False):
        if len(raw_mega_data) != 0 and var_name in raw_mega_data.keys():
            print(f"loading {var_name} from AzerothAuctionAssassinData/mega_data.json")
            var_value = raw_mega_data[var_name]
        elif os.getenv(var_name):
            print(f"loading {var_name} from environment variables")
            var_value = os.getenv(var_name)
        elif required:
            raise Exception(
                f"Error required variable {var_name} not found in env or mega_data.json"
            )
        else:
            print(f"Optional variable {var_name} not found in env or mega_data.json")
            var_value = None

        # need to do this no matter where we get the region from
        if var_name == "WOW_REGION":
            if var_value not in [
                "EU",
                "NA",
                "NACLASSIC",
                "NASODCLASSIC",
                "EUCLASSIC",
                "EUSODCLASSIC",
                "NAFOREVER",
                "EUFOREVER",
            ]:
                raise Exception(f"error {var_value} not a valid region")

        # default to all but change for classic
        if var_name == "FACTION":
            if not var_value:
                var_value = "all"
            if var_value not in [
                "all",
                "horde",
                "alliance",
                "booty bay",
            ]:
                print(f"error {var_value} not a valid faction, default to scan all")
                var_value = "all"

        # default to 48 threads if not set
        if var_name == "MEGA_THREADS":
            if str(var_value).isdigit() or isinstance(var_value, int):
                if 1 < int(var_value):
                    var_value = int(var_value)
                else:
                    var_value = 48
            else:
                var_value = 48

        if var_name == "SCAN_TIME_MAX":
            if str(var_value).isnumeric() or isinstance(var_value, int):
                if 1 <= int(var_value) < 15:
                    var_value = int(var_value)
                else:
                    var_value = 3
            else:
                var_value = 3

        if var_name == "SCAN_TIME_MIN":
            if str(var_value).replace("-", "").isnumeric() or isinstance(
                var_value, int
            ):
                if -10 <= int(var_value) < 10:
                    var_value = int(var_value)
                else:
                    var_value = 1
            else:
                var_value = 1

        if var_name == "TOKEN_PRICE":
            if str(var_value).isnumeric() or isinstance(var_value, int):
                if 1 <= int(var_value) <= 10000000:
                    var_value = int(var_value)
                else:
                    var_value = 1
            else:
                var_value = 1

        # handle cases where we need a default value to be true or false
        def process_var(var_value, default_behaviour):
            if (
                str(var_value).lower() == str(default_behaviour).lower()
                or var_value == default_behaviour
            ):
                return default_behaviour
            else:
                return not default_behaviour

        default_true = ["NO_RUSSIAN_REALMS", "REFRESH_ALERTS", "USE_POST_MIDNIGHT_ILVL"]
        default_false = ["DEBUG", "NO_LINKS"]

        if var_name in default_true:
            var_value = process_var(var_value, True)
        if var_value in default_false:
            var_value = process_var(var_value, False)

        return var_value

    # access token setter
    @retry(stop=stop_after_attempt(10))
    def check_access_token(self):
        # tokens are valid for 24 hours
        if (
            int(datetime.now().timestamp()) - self.access_token_creation_unix_time
            < 20 * 60 * 60
        ):
            return self.access_token
        # if over 20 hours make a new token and reset the creation time
        else:
            response = requests.post(
                "https://oauth.battle.net/token",
                data={"grant_type": "client_credentials"},
                auth=(self.WOW_CLIENT_ID, self.WOW_CLIENT_SECRET),
            )

            if response.status_code != 200:
                raise Exception(
                    f"Failed to get blizzard oauth access token. Try again at: https://develop.battle.net/access/clients . Status code: {response.status_code}, Response: {response.text}"
                )

            access_token_raw = response.json()

            if "access_token" not in access_token_raw:
                raise Exception(
                    f"No access token in response. Response: {access_token_raw}"
                )

            self.access_token = access_token_raw["access_token"]
            self.access_token_creation_unix_time = int(datetime.now().timestamp())
            return self.access_token

    def __set_item_names(self):
        if self.IS_FOREVER:
            try:
                item_names = get_forever_itemnames(list(self.DESIRED_ITEMS))
            except (requests.RequestException, ValueError) as error:
                print(f"Forever names unavailable; alerts will use item IDs: {error}")
                item_names = {}
        else:
            item_names = get_itemnames()
        item_names = {
            int(id): name
            for id, name in item_names.items()
            if int(id) in self.DESIRED_ITEMS.keys()
        }
        return item_names

    def __set_desired_items(self, item_list_name, path_to_data=None):
        file_name = f"{item_list_name}.json"
        env_var_name = item_list_name.upper()
        desired_items_raw = {}

        if path_to_data:
            if os.path.exists(path_to_data):
                desired_items_raw = json.load(open(path_to_data))
            else:
                print(f"File not found: {path_to_data}")
        else:
            file_path = f"AzerothAuctionAssassinData/{file_name}"
            if os.path.exists(file_path):
                desired_items_raw = json.load(open(file_path))
            else:
                print(f"File not found: {file_path}")

        # if file is not set use env var
        if len(desired_items_raw) == 0:
            print(
                f"no desired items found in AzerothAuctionAssassinData/{file_name} pulling from env vars"
            )
            if os.getenv(env_var_name):
                desired_items_raw = json.loads(os.getenv(env_var_name))
            else:
                print(f"skipping {item_list_name} its not set in file or env var")
                desired_items_raw = {}

        # convert to int keys and float values
        desired_items = {}
        for k, v in desired_items_raw.items():
            desired_items[int(k)] = float(v)
        return desired_items

    def __set_desired_ilvl_list(self, path_to_data=None):
        item_list_name = "desired_ilvl_list"
        file_name = f"{item_list_name}.json"
        env_var_name = item_list_name.upper()
        ilvl_info = {}

        if path_to_data:
            if os.path.exists(path_to_data):
                ilvl_info = json.load(open(path_to_data))
            else:
                print(f"File not found: {path_to_data}")
        else:
            file_path = f"AzerothAuctionAssassinData/{file_name}"
            if os.path.exists(file_path):
                ilvl_info = json.load(open(file_path))
            else:
                print(f"File not found: {file_path}")

        # if file is not set use env var
        if len(ilvl_info) == 0:
            print(
                f"no desired items found in AzerothAuctionAssassinData/{file_name} pulling from env vars"
            )
            if os.getenv(env_var_name):
                ilvl_info = json.loads(os.getenv(env_var_name))
            else:
                print(f"skipping {item_list_name} its not set in file or env var")
                return []

        # Group items by ilvl
        ilvl_groups = defaultdict(list)
        broad_groups = []
        for item in ilvl_info:
            if "item_ids" not in item or len(item["item_ids"]) == 0:
                broad_groups.append(item)
            else:
                ilvl_groups[item["ilvl"]].append(item["item_ids"])

        DESIRED_ILVL_LIST = []

        # groups with user defined ilvls
        for ilvl, item_id_groups in ilvl_groups.items():
            # Flatten the list of item ids
            all_item_ids = [item_id for group in item_id_groups for item_id in group]
            item_names, item_ids, base_ilvls, base_required_levels = get_ilvl_items(
                ilvl, all_item_ids
            )

            for item in ilvl_info:
                if item["ilvl"] == ilvl:
                    snipe_info, min_ilvl = self.__set_desired_ilvl(
                        item, item_names, base_ilvls, base_required_levels
                    )
                    DESIRED_ILVL_LIST.append(snipe_info)

        # broad groups
        if broad_groups:
            # with a broad group we dont care about ilvl or item_ids
            # its the same generic info for all of them
            item_names, item_ids, base_ilvls, base_required_levels = get_ilvl_items()
            # add the item names an base ilvl to each broad group
            for item in broad_groups:
                snipe_info, min_ilvl = self.__set_desired_ilvl(
                    item, item_names, base_ilvls, base_required_levels
                )
                DESIRED_ILVL_LIST.append(snipe_info)

        return DESIRED_ILVL_LIST

    def __set_desired_ilvl(
        self, ilvl_info, item_names, base_ilvls, base_required_levels
    ):
        # Set default values if not present
        ilvl_info["item_ids"] = ilvl_info.get("item_ids", [])
        ilvl_info["required_min_lvl"] = ilvl_info.get("required_min_lvl", 1)
        ilvl_info["required_max_lvl"] = ilvl_info.get("required_max_lvl", 1000)
        ilvl_info["max_ilvl"] = ilvl_info.get("max_ilvl", 10000)
        ilvl_info["bonus_lists"] = ilvl_info.get("bonus_lists", [])
        ilvl_info["modifier_values"] = ilvl_info.get("modifier_values", [])
        ilvl_info["modifier_objects"] = ilvl_info.get("modifier_objects", [])
        ilvl_info["sockets"] = ilvl_info.get("sockets", False)
        ilvl_info["speed"] = ilvl_info.get("speed", False)
        ilvl_info["leech"] = ilvl_info.get("leech", False)
        ilvl_info["avoidance"] = ilvl_info.get("avoidance", False)
        ilvl_info["crit"] = ilvl_info.get("crit", False)
        ilvl_info["haste"] = ilvl_info.get("haste", False)
        ilvl_info["mastery"] = ilvl_info.get("mastery", False)
        ilvl_info["versatility"] = ilvl_info.get("versatility", False)

        required_keys = {
            "ilvl",
            "max_ilvl",
            "buyout",
            "sockets",
            "speed",
            "leech",
            "avoidance",
            "crit",
            "haste",
            "mastery",
            "versatility",
            "item_ids",
            "required_min_lvl",
            "required_max_lvl",
            "bonus_lists",
            "modifier_values",
            "modifier_objects",
        }

        # Check if all required keys are present
        missing_keys = required_keys - set(ilvl_info.keys())
        if missing_keys:
            raise Exception(
                f"Error: Missing required keys {missing_keys} in ilvl_info:\n{ilvl_info}"
            )

        snipe_info = {}
        bool_vars = [
            "sockets",
            "speed",
            "leech",
            "avoidance",
            "crit",
            "haste",
            "mastery",
            "versatility",
        ]
        int_vars = [
            "ilvl",
            "max_ilvl",
            "required_min_lvl",
            "required_max_lvl",
        ]
        float_vars = ["buyout"]
        for key, value in ilvl_info.items():
            if key in bool_vars:
                if isinstance(ilvl_info[key], bool):
                    snipe_info[key] = value
                else:
                    raise Exception(f"error in ilvl info '{key}' must be true or false")
            elif key in int_vars:
                if isinstance(ilvl_info[key], int):
                    snipe_info[key] = value
                else:
                    raise Exception(f"error in ilvl info '{key}' must be an int")
            elif key in float_vars:
                # buyout can be a float or an int
                if isinstance(ilvl_info[key], float) or isinstance(ilvl_info[key], int):
                    snipe_info[key] = value
                else:
                    raise Exception(f"error in ilvl info '{key}' must be a float")

        # Validate bonus lists are integers
        if ilvl_info["bonus_lists"] != [] and not all(
            isinstance(x, int) for x in ilvl_info["bonus_lists"]
        ):
            raise Exception(
                "error in ilvl info 'bonus_lists' must contain only integers"
            )
        if ilvl_info["modifier_values"] != [] and not all(
            isinstance(x, int) for x in ilvl_info["modifier_values"]
        ):
            raise Exception(
                "error in ilvl info 'modifier_values' must contain only integers"
            )
        if ilvl_info["modifier_objects"] != []:
            if not all(isinstance(x, dict) for x in ilvl_info["modifier_objects"]):
                raise Exception(
                    "error in ilvl info 'modifier_objects' must contain only objects"
                )
            for obj in ilvl_info["modifier_objects"]:
                if not isinstance(obj.get("type"), int) or not isinstance(
                    obj.get("value"), int
                ):
                    raise Exception(
                        "error in ilvl info 'modifier_objects' entries must include int 'type' and int 'value'"
                    )

        if ilvl_info["item_ids"] == []:
            snipe_info["item_names"] = item_names
            snipe_info["item_ids"] = set(item_names.keys())
            snipe_info["base_ilvls"] = {} if self.USE_POST_MIDNIGHT_ILVL else base_ilvls
            snipe_info["base_required_levels"] = base_required_levels
            snipe_info["bonus_lists"] = ilvl_info["bonus_lists"]
            snipe_info["modifier_values"] = ilvl_info["modifier_values"]
            snipe_info["modifier_objects"] = ilvl_info["modifier_objects"]
        else:
            snipe_info["item_names"] = {
                item_id: item_names.get(item_id, "foobar")
                for item_id in ilvl_info["item_ids"]
            }
            snipe_info["item_ids"] = set(ilvl_info["item_ids"])
            if self.USE_POST_MIDNIGHT_ILVL:
                snipe_info["base_ilvls"] = {}
            else:
                snipe_info["base_ilvls"] = {
                    item_id: base_ilvls.get(item_id, 1)
                    for item_id in ilvl_info["item_ids"]
                }
            snipe_info["base_required_levels"] = {
                item_id: base_required_levels.get(item_id, 1)
                for item_id in ilvl_info["item_ids"]
            }
            snipe_info["bonus_lists"] = ilvl_info["bonus_lists"]
            snipe_info["modifier_values"] = ilvl_info["modifier_values"]
            snipe_info["modifier_objects"] = ilvl_info["modifier_objects"]

        return snipe_info, ilvl_info["ilvl"]

    def __set_desired_pet_ilvl_list(self, path_to_data=None):
        item_list_name = "desired_pet_ilvl_list"
        file_name = f"{item_list_name}.json"
        env_var_name = item_list_name.upper()
        pet_ilvl_info = {}

        if path_to_data:
            if os.path.exists(path_to_data):
                pet_ilvl_info = json.load(open(path_to_data))
            else:
                print(f"File not found: {path_to_data}")
        else:
            file_path = f"AzerothAuctionAssassinData/{file_name}"
            if os.path.exists(file_path):
                pet_ilvl_info = json.load(open(file_path))
            else:
                print(f"File not found: {file_path}")

        # if file is not set use env var
        if len(pet_ilvl_info) == 0:
            print(
                f"no desired items found in AzerothAuctionAssassinData/{file_name} pulling from env vars"
            )
            if os.getenv(env_var_name):
                pet_ilvl_info = json.loads(os.getenv(env_var_name))
            else:
                print(f"skipping {item_list_name} its not set in file or env var")
                return []

        # Validate and process each pet entry
        processed_pet_list = []
        for pet in pet_ilvl_info:
            pet["minQuality"] = int(pet.get("minQuality", -1))
            pet["excludeBreeds"] = list(pet.get("excludeBreeds", []))
            if not all(
                key in pet
                for key in ["petID", "price", "minLevel", "minQuality", "excludeBreeds"]
            ):
                raise Exception(
                    f"Error: Each pet entry must contain 'petID', 'price', 'minLevel', 'minQuality', 'excludeBreeds'. Found: {pet}"
                )

            # Validate types and convert as needed
            processed_pet = {
                "petID": int(pet["petID"]),  # Match the API's
                "price": int(pet["price"]),
                "minLevel": int(pet["minLevel"]),  # Handle both string and int inputs
                "minQuality": pet["minQuality"],
                "excludeBreeds": [int(breed) for breed in pet["excludeBreeds"]],
            }

            # Validate value ranges
            if not (1 <= processed_pet["minLevel"] <= 25):
                raise Exception(
                    f"Error: minLevel must be between 1 and 25. Found: {processed_pet['minLevel']}"
                )
            if processed_pet["price"] <= 0:
                raise Exception(
                    f"Error: price must be greater than 0. Found: {processed_pet['price']}"
                )

            processed_pet_list.append(processed_pet)

        return processed_pet_list

    def __set_realm_names(self):
        if self.IS_FOREVER:
            file_path = f"AzerothAuctionAssassinData/{self.REGION.lower()}-wow-connected-realm-ids.json"
            markets = forever.load_markets(file_path)
            return forever.filter_markets(markets, self.FACTION)
        realm_names = json.load(
            open(
                f"AzerothAuctionAssassinData/{str(self.REGION).lower()}-wow-connected-realm-ids.json"
            )
        )
        if self.NO_RUSSIAN_REALMS:
            russian_realm_ids = get_wow_russian_realm_ids()
            realm_names = {
                k: v for k, v in realm_names.items() if v not in russian_realm_ids
            }
        return realm_names

    def __validate_snipe_lists(self):
        if self.IS_FOREVER and not self.WOW_SERVER_NAMES:
            raise Exception(
                f"No Forever feeds are selected for {self.REGION} and faction "
                f"{self.FACTION}. Add feeds in Realm Lists."
            )
        if (
            len(self.DESIRED_ITEMS) == 0
            and len(self.DESIRED_PETS) == 0
            and len(self.DESIRED_ILVL_ITEMS) == 0
            and len(self.DESIRED_ILVL_LIST) == 0
            and len(self.DESIRED_PET_ILVL_LIST) == 0
        ):
            error_message = "Error no snipe data found!\n"
            error_message += "You need to set env vars for DESIRED_ITEMS or DESIRED_PETS, DESIRED_ILVL, DESIRED_ILVL_LIST or DESIRED_PET_ILVL_LIST\n"
            error_message += "Or you need to set up your AzerothAuctionAssassinData/ json files with one of the following files:\n"
            error_message += "- desired_items.json\n"
            error_message += "- desired_pets.json\n"
            error_message += "- desired_ilvl.json\n"
            error_message += "- desired_ilvl_list.json\n"
            error_message += "- desired_pet_ilvl_list.json\n"
            raise Exception(error_message)

    def get_untracked_forever_feeds(self):
        if not forever.is_forever(self.REGION):
            return []
        now = time.monotonic()
        return sorted(
            feed
            for feed in set(self.WOW_SERVER_NAMES.values()) - set(self.upload_timers)
            if getattr(self, "forever_failures", {}).get(feed, {}).get("next_retry", 0)
            <= now
            and getattr(self, "forever_last_attempt", {}).get(feed, float("-inf"))
            <= now - 60
        )

    def get_upload_time_list(self):
        return list(self.upload_timers.values())

    def get_upload_time_minutes(self):
        """Sorted unique minutes parsed from Last-Modified (empty until at least one AH pull)."""
        seen = {
            realm["lastUploadMinute"]
            for realm in self.get_upload_time_list()
            if realm.get("lastUploadMinute") is not None
        }
        return sorted(seen)

    def format_upload_time_minutes(self):
        mins = self.get_upload_time_minutes()
        if not mins:
            return "none yet (no Last-Modified collected — run one AH scan first)"
        return ", ".join(str(m) for m in mins)

    def get_realm_names(self, connectedRealmId):
        # Match JSON int/str realm IDs to API numeric connected realm IDs
        realm_names = []
        try:
            want = int(connectedRealmId)
            for name, rid in self.WOW_SERVER_NAMES.items():
                try:
                    if int(rid) == want:
                        realm_names.append(name)
                except (TypeError, ValueError):
                    continue
        except (TypeError, ValueError):
            for name, rid in self.WOW_SERVER_NAMES.items():
                if rid == connectedRealmId:
                    realm_names.append(name)
        realm_names.sort()
        return realm_names

    #### AH API CALLS ####
    @retry(stop=stop_after_attempt(3), retry_error_callback=lambda state: {})
    def get_listings_single(self, connectedRealmId: int):
        if forever.is_forever(self.REGION):
            failures = self.forever_failures
            if (
                failures.get(connectedRealmId, {}).get("next_retry", 0)
                > time.monotonic()
            ):
                return None
            if not hasattr(self, "forever_last_attempt"):
                self.forever_last_attempt = {}
            self.forever_last_attempt[connectedRealmId] = time.monotonic()
            try:
                data = self._make_ah_api_request(
                    forever.auction_url(self.REGION, connectedRealmId), connectedRealmId
                )
                if not isinstance(data, dict):
                    raise ValueError(
                        f"Forever feed {connectedRealmId} returned a non-object payload"
                    )
                if data.get("skipped"):
                    failures.pop(connectedRealmId, None)
                    return None
                auctions = data.get("auctions", [])
                if not isinstance(auctions, list):
                    raise ValueError(
                        f"Forever feed {connectedRealmId} returned a non-list auctions payload"
                    )
                failures.pop(connectedRealmId, None)
                return auctions
            except Exception as error:
                attempts = min(
                    failures.get(connectedRealmId, {}).get("attempts", 0) + 1, 7
                )
                wait = min(300, 5 * 2 ** (attempts - 1))
                failures[connectedRealmId] = {
                    "attempts": attempts,
                    "next_retry": time.monotonic() + wait,
                }
                print(
                    f"Forever feed {connectedRealmId} failed; retrying in {wait}s: {error}"
                )
                return []
        if connectedRealmId in [-1, -2]:
            print(f"gather data from {self.REGION} commodities")
            auction_info = self.make_commodity_ah_api_request()
            if auction_info is None:
                return []
            if auction_info.get("skipped"):
                return None
            return auction_info["auctions"]
        else:
            print(
                f"gather data from connectedRealmId {connectedRealmId} of region {self.REGION}"
            )

        all_auctions = []
        skipped_endpoints = 0
        if "CLASSIC" in self.REGION:
            if self.FACTION == "alliance":
                endpoints = ["/2"]
            elif self.FACTION == "horde":
                endpoints = ["/6"]
            elif self.FACTION == "booty bay":
                endpoints = ["/7"]
            else:
                endpoints = ["/2", "/6", "/7"]
        else:
            endpoints = [""]

        for endpoint in endpoints:
            url = self.construct_api_url(connectedRealmId, endpoint)

            auction_info = self.make_ah_api_request(url, connectedRealmId, endpoint)
            if auction_info is None or "auctions" not in auction_info:
                print(
                    f"{self.REGION} {str(connectedRealmId)} realm data, no auctions found"
                )
                continue
            if auction_info.get("skipped"):
                skipped_endpoints += 1
                continue
            # merge all the auctions
            all_auctions.extend(auction_info["auctions"])

        if skipped_endpoints == len(endpoints):
            return None
        return all_auctions

    def construct_api_url(self, connectedRealmId, endpoint):
        if forever.is_forever(self.REGION):
            return forever.auction_url(self.REGION, connectedRealmId)
        base_url = (
            "https://us.api.blizzard.com"
            if "NA" in self.REGION
            else "https://eu.api.blizzard.com"
        )
        namespace = "dynamic-us" if "NA" in self.REGION else "dynamic-eu"
        locale = "en_US" if "NA" in self.REGION else "en_EU"

        if "SOD" in self.REGION:
            namespace = f"dynamic-classic1x-{namespace.split('-')[-1]}"
        elif "CLASSIC" in self.REGION:
            namespace = f"dynamic-classic-{namespace.split('-')[-1]}"

        url = f"{base_url}/data/wow/connected-realm/{str(connectedRealmId)}/auctions{endpoint}?namespace={namespace}&locale={locale}"

        return url

    @retry(
        stop=stop_after_attempt(10),
        retry=retry_if_exception_type(requests.RequestException),
        retry_error_callback=lambda retry_state: {"auctions": []},
    )
    def make_ah_api_request(self, url, connectedRealmId, endpoint=""):
        return self._make_ah_api_request(url, connectedRealmId, endpoint)

    def _make_ah_api_request(self, url, connectedRealmId, endpoint=""):
        timer_key = (connectedRealmId, endpoint) if endpoint else connectedRealmId
        with self.get_if_modified(url, timer_key) as req:
            if req.status_code == 304:
                print(
                    f"Skip realm {connectedRealmId} ({self.REGION}): data has not updated yet (304 Not Modified)"
                )
                return {"auctions": [], "skipped": True}

            # check for api errors
            if req.status_code == 429:
                error_message = f"{req} BLIZZARD too many requests error on {self.REGION} {str(connectedRealmId)} realm data, skipping"
                print(error_message)
                time.sleep(3)
                raise Exception(error_message)
            elif req.status_code != 200:
                error_message = f"{req} BLIZZARD error getting {self.REGION} {str(connectedRealmId)} realm data"
                print(error_message)
                time.sleep(1)
                raise Exception(error_message)

            # Use req.headers directly — CaseInsensitiveDict; dict(req.headers) keeps wire casing
            # so "Last-Modified" in dict(...) misses Blizzard's "last-modified".
            last_upload_time_raw = req.headers.get("Last-Modified")
            if last_upload_time_raw:
                try:
                    # If unchanged, data has not updated yet; skip processing
                    if (
                        self.upload_timers.get(timer_key, {}).get("lastUploadTimeRaw")
                        == last_upload_time_raw
                    ):
                        print(
                            f"Skip realm {connectedRealmId} ({self.REGION}): data has not updated yet (Last-Modified unchanged: {last_upload_time_raw})"
                        )
                        return {"auctions": [], "skipped": True}
                except Exception as ex:
                    print(f"The exception was:", ex)
            else:
                print(
                    "No Last-Modified header found in response. Headers received: "
                    f"{dict(req.headers)}"
                )

            auction_info = self.parse_dump(req)
            if last_upload_time_raw:
                try:
                    self.update_local_timers(
                        connectedRealmId, last_upload_time_raw, req.headers, endpoint
                    )
                except Exception as ex:
                    print(f"The exception was:", ex)
            return auction_info

    def parse_dump(self, req):
        # Dumps are ~9x smaller gzipped, so threads waiting on a parse hold the
        # gzipped bytes. One read and one gunzip also skip req.content, which
        # inflates a dump in 10 KB pieces: slow, and it fragments the heap.
        gzipped = req.headers.get("Content-Encoding") == "gzip"
        try:
            body = req.raw.read(decode_content=False) if gzipped else req.content
        except urllib3.exceptions.HTTPError as ex:
            # a RequestException, so @retry refetches a broken download
            raise requests.exceptions.ConnectionError(
                f"download of {req.url} broke off: {ex!r}"
            ) from ex
        # Parsing holds the GIL, so parallel parses finish no sooner. One at a
        # time keeps one dump of objects in memory instead of one per thread.
        with self.parse_lock:
            try:
                if gzipped:
                    body = gzip.decompress(body)
                dump = orjson.loads(body)
            except (orjson.JSONDecodeError, EOFError, OSError, zlib.error) as ex:
                # a RequestException, so @retry refetches a truncated dump
                raise requests.exceptions.ContentDecodingError(
                    f"bad dump from {req.url}: {ex!r}"
                ) from ex
            del body
            if isinstance(dump, dict) and isinstance(dump.get("auctions"), list):
                dump["auctions"] = [a for a in dump["auctions"] if self.is_wanted(a)]
            return dump

    def is_wanted(self, auction):
        item = auction["item"]
        if item["id"] in self.wanted_items:
            return True
        # every caged battle pet is item 82800; the species says which pet
        return item["id"] == 82800 and item.get("pet_species_id") in self.wanted_pets

    def wait_for_rate_limit(self):
        with self.rate_lock:
            now = time.monotonic()
            start = max(now, self.next_request_at)
            self.next_request_at = start + self.request_interval
        time.sleep(start - now)

    def get_if_modified(self, url, dataSetID):
        """GET a dump conditionally on the Last-Modified we last processed.

        An unchanged dump answers 304 with no body, so the keep-alive connection
        goes straight back to the pool. stream=True keeps a server that ignores
        If-Modified-Since from making us download a dump the caller skips.
        """
        headers = {"Authorization": f"Bearer {self.check_access_token()}"}
        last_seen = self.upload_timers.get(dataSetID, {}).get("lastUploadTimeRaw")
        if last_seen:
            headers["If-Modified-Since"] = last_seen
        self.wait_for_rate_limit()
        req = self.session.get(url, headers=headers, timeout=20, stream=True)
        if req.status_code == 304:
            req.content  # drain the empty body so the connection is reused
        return req

    def update_local_timers(
        self, dataSetID, lastUploadTimeRaw, response_headers=None, endpoint=""
    ):
        if forever.is_forever(self.REGION):
            feed_type = "commodityListings" if int(dataSetID) < 0 else "singleMinPrices"
            tableName = f"{self.REGION.replace('FOREVER', '')}_forever_{abs(int(dataSetID))}_{feed_type}"
            dataSetName = self.get_realm_names(dataSetID)
        elif dataSetID == -1:
            tableName = f"{self.REGION}_retail_commodityListings"
            dataSetName = [f"{self.REGION} Commodities"]
        elif dataSetID == -2:
            tableName = f"{self.REGION}_retail_commodityListings"
            dataSetName = [f"{self.REGION} Commodities"]
        else:
            tableName = f"{dataSetID}_singleMinPrices"
            dataSetName = self.get_realm_names(dataSetID)

        lastUploadMinute = int(lastUploadTimeRaw.split(":")[1])
        lastUploadUnix = int(
            datetime.strptime(lastUploadTimeRaw, "%a, %d %b %Y %H:%M:%S %Z").timestamp()
        )
        new_realm_time = {
            "dataSetID": dataSetID,
            "dataSetName": dataSetName,
            "lastUploadMinute": lastUploadMinute,
            "lastUploadTimeRaw": lastUploadTimeRaw,
            "lastUploadUnix": lastUploadUnix,
            "region": self.REGION,
            "tableName": tableName,
        }
        if response_headers is not None:
            hdr_dump = dict(sorted((k, v) for k, v in response_headers.items()))
            new_realm_time["last_http_headers"] = hdr_dump
            print(
                f"AH timer update dataSetID={dataSetID} Last-Modified={lastUploadTimeRaw!r} "
                f"parsed_minute={lastUploadMinute}\n"
                f"Full response headers ({len(hdr_dump)} keys):\n"
                f"{json.dumps(hdr_dump, indent=2)}"
            )
        # Keep the realm ID in the record for scheduling; faction timestamps are independent.
        timer_key = (dataSetID, endpoint) if endpoint else dataSetID
        self.upload_timers[timer_key] = new_realm_time

    @retry(
        stop=stop_after_attempt(10),
        retry=retry_if_exception_type(requests.RequestException),
        retry_error_callback=lambda retry_state: {"auctions": []},
    )
    def make_commodity_ah_api_request(self):
        if self.REGION == "NA":
            url = f"https://us.api.blizzard.com/data/wow/auctions/commodities?namespace=dynamic-us&locale=en_US"
            connectedRealmId = -1
        elif self.REGION == "EU":
            url = f"https://eu.api.blizzard.com/data/wow/auctions/commodities?namespace=dynamic-eu&locale=en_EU"
            connectedRealmId = -2
        else:
            raise Exception(
                f"invalid region {self.REGION} passed to get_raw_commodity_listings()"
            )
        with self.get_if_modified(url, connectedRealmId) as req:
            if req.status_code == 304:
                print(
                    f"Skip {self.REGION} commodities: data has not updated yet (304 Not Modified)"
                )
                return {"auctions": [], "skipped": True}

            # check for api errors
            if req.status_code == 429:
                error_message = f"{req} BLIZZARD too many requests error on {self.REGION} commodities data, skipping"
                print(error_message)
                time.sleep(3)
                raise Exception(error_message)
            elif req.status_code != 200:
                error_message = f"{req} BLIZZARD error getting {self.REGION} {str(connectedRealmId)} realm data"
                print(error_message)
                time.sleep(1)
                raise Exception(error_message)

            last_upload_time_raw = req.headers.get("Last-Modified")
            if last_upload_time_raw:
                try:
                    # If unchanged, data has not updated yet; skip processing
                    if (
                        self.upload_timers.get(connectedRealmId, {}).get(
                            "lastUploadTimeRaw"
                        )
                        == last_upload_time_raw
                    ):
                        print(
                            f"Skip {self.REGION} commodities: data has not updated yet (Last-Modified unchanged: {last_upload_time_raw})"
                        )
                        return {"auctions": [], "skipped": True}
                except Exception as ex:
                    print(f"The exception was:", ex)
            else:
                print(
                    "No Last-Modified header found on commodities response. Headers received: "
                    f"{dict(req.headers)}"
                )

            auction_info = self.parse_dump(req)
            if last_upload_time_raw:
                try:
                    self.update_local_timers(
                        connectedRealmId, last_upload_time_raw, req.headers
                    )
                except Exception as ex:
                    print(f"The exception was:", ex)
            return auction_info

    @retry(
        stop=stop_after_attempt(10),
        retry=retry_if_exception_type(requests.RequestException),
        retry_error_callback=lambda retry_state: None,
    )
    def get_wow_token_price(self):
        """
        Get the current WoW token price from the Blizzard API.

        Returns:
            float: Token price in gold, or None if the request fails
        """
        if self.REGION == "NA":
            url = "https://us.api.blizzard.com/data/wow/token/index?namespace=dynamic-us&locale=en_US"
        elif self.REGION == "EU":
            url = "https://eu.api.blizzard.com/data/wow/token/index?namespace=dynamic-eu&locale=en_EU"
        else:
            print(f"WoW tokens not available for region {self.REGION}")
            return None

        headers = {"Authorization": f"Bearer {self.check_access_token()}"}
        req = self.session.get(url, headers=headers, timeout=20)

        # check for api errors
        if req.status_code == 429:
            error_message = f"{req} BLIZZARD too many requests error getting WoW token price for {self.REGION}"
            print(error_message)
            time.sleep(3)
            raise Exception(error_message)
        elif req.status_code != 200:
            error_message = (
                f"{req} BLIZZARD error getting WoW token price for {self.REGION}"
            )
            print(error_message)
            time.sleep(1)
            raise Exception(error_message)

        token_data = req.json()

        # Validate the response structure
        if "price" not in token_data or "last_updated_timestamp" not in token_data:
            print(f"Invalid token data structure: {token_data}")
            return None

        return token_data["price"] / 10000

    #### GENERAL USE FUNCTIONS ####
    def send_discord_message(self, message):
        send_discord_message(message, self.WEBHOOK_URL)

    def send_discord_embed(self, embed):
        send_embed_discord(embed, self.WEBHOOK_URL)
