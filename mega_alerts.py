#!/usr/bin/python3
from __future__ import print_function
import time, json, random, os, sys
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from utils.helpers import (
    create_oribos_exchange_pet_link,
    create_oribos_exchange_item_link,
    get_wow_russian_realm_ids,
    create_embed,
    split_list,
    release_free_memory,
)
from utils.ilvl_resolver import resolve_post_midnight_ilvl
from PyQt5.QtCore import QThread, pyqtSignal
import utils.mega_data_setup
from utils import forever


# Add at the beginning of the file, after imports
class StreamToFile:
    def __init__(self, filepath):
        self.filepath = filepath
        self.terminal_out = sys.stdout
        self.terminal_err = sys.stderr
        # Ensure log directory exists
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        # Clear previous log file
        with open(self.filepath, "w", encoding="utf-8") as f:
            f.write(f"=== Log started at {datetime.now()} ===\n")

        # Redirect both stdout and stderr
        sys.stdout = self
        sys.stderr = self

    def write(self, text):
        self.terminal_out.write(text)
        with open(self.filepath, "a", encoding="utf-8") as f:
            f.write(text)

    def flush(self):
        self.terminal_out.flush()
        self.terminal_err.flush()


class Alerts(QThread):
    completed = pyqtSignal(int)
    progress = pyqtSignal(str)

    def __init__(
        self,
        path_to_data_files=None,
        path_to_desired_items=None,
        path_to_desired_pets=None,
        path_to_desired_ilvl_items=None,
        path_to_desired_ilvl_list=None,
    ):
        super(Alerts, self).__init__()
        self.running = True
        self.path_to_data_files = path_to_data_files
        self.path_to_desired_items = path_to_desired_items
        self.path_to_desired_pets = path_to_desired_pets
        self.path_to_desired_ilvl_items = path_to_desired_ilvl_items
        self.path_to_desired_ilvl_list = path_to_desired_ilvl_list
        self.alert_record = []

        # Setup logging
        log_path = os.path.join(os.getcwd(), "AzerothAuctionAssassinData", "logs")
        os.makedirs(log_path, exist_ok=True)
        log_file = os.path.join(
            log_path, f"mega_alerts_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        )
        # Create stream handler that captures both stdout and stderr
        self.stream_handler = StreamToFile(log_file)
        print(f"Starting Mega Alerts at {datetime.now()}")
        print(f"Log file created at: {log_file}")

    def run(self):
        #### FUNCTIONS ####
        def pull_single_realm_data(connected_id):
            auctions = mega_data.get_listings_single(connected_id)
            if auctions is None:
                return  # skipped (Last-Modified unchanged), already logged
            clean_auctions = clean_listing_data(auctions, connected_id)
            if connected_id in [-1, -2]:
                check_token_price()
            if not clean_auctions or len(clean_auctions) == 0:
                return

            russian_realms = get_wow_russian_realm_ids()
            # construct message
            suffix = (
                " **(RU)**\n"
                if clean_auctions[0]["realmID"] in russian_realms
                else "\n"
            )
            is_russian_realm = (
                "**(Russian Realm)**"
                if clean_auctions[0]["realmID"] in russian_realms
                else ""
            )

            # add details on each snipe to the message
            embed_fields = []
            pending_alerts = []
            for auction in clean_auctions:
                if not self.running:
                    break

                if "itemID" in auction:
                    id_msg = f"`itemID:` {auction['itemID']}\n"
                    saddlebag_link_id = auction["itemID"]
                    if "tertiary_stats" in auction:
                        item_name = mega_data.DESIRED_ILVL_NAMES[auction["itemID"]]
                        # old method
                        # id_msg += f"`Name:` {item_name}\n"
                        id_msg += f"`ilvl:` {auction['ilvl']}\n"
                        if auction["tertiary_stats"]:
                            id_msg += f"`tertiary_stats:` {auction['tertiary_stats']}\n"
                        if auction.get("secondary_stats"):
                            id_msg += (
                                f"`secondary_stats:` {auction['secondary_stats']}\n"
                            )
                    elif auction["itemID"] in mega_data.ITEM_NAMES:
                        item_name = mega_data.ITEM_NAMES[auction["itemID"]]
                        # old method
                        # id_msg += f"`Name:` {item_name}\n"
                    else:
                        item_name = "Unknown Item"
                        # old method
                        # id_msg += f"`Name:` {item_name}\n"
                    embed_name = item_name
                    if (
                        "required_lvl" in auction
                        and auction["required_lvl"] is not None
                    ):
                        id_msg += f"`required_lvl:` {auction['required_lvl']}\n"
                    if "tertiary_stats" in auction:
                        id_msg += f"`bonus_ids:` {list(auction['bonus_ids'])}\n"
                        id_msg += f"`modifiers:` {auction.get('modifiers', [])}\n"
                else:
                    id_msg = f"`petID:` {auction['petID']}\n"
                    saddlebag_link_id = auction["petID"]
                    if auction["petID"] in mega_data.PET_NAMES:
                        pet_name = mega_data.PET_NAMES[auction["petID"]]
                        # old method
                        # id_msg += f"`Name:` {pet_name}\n"
                    else:
                        pet_name = "Unknown Pet"
                        # old method
                        # id_msg += f"`Name:` {pet_name}\n"
                    if "pet_level" in auction:
                        id_msg += f"`pet_level:` {auction['pet_level']}\n"
                    if "quality" in auction:
                        id_msg += f"`quality:` {auction['quality']}\n"
                    if "breed" in auction:
                        id_msg += f"`breed:` {auction['breed']}\n"

                    embed_name = pet_name

                message = ""
                # old method
                # message += f"`region:` {mega_data.REGION}` realmID:` {auction['realmID']} {is_russian_realm}\n"
                # message += f"`realmNames`: {auction['realmNames']}{suffix}\n"
                message += id_msg

                # Add item links, if available
                link_label = (
                    "Wowhead link"
                    if mega_data.WOWHEAD_LINK and "itemID" in auction
                    else "Undermine link"
                )
                link_url = (
                    f"https://www.wowhead.com/{'forever/' if forever.is_forever(mega_data.REGION) else ''}item={auction['itemID']}"
                    if mega_data.WOWHEAD_LINK and "itemID" in auction
                    else auction["itemlink"]
                )
                if not mega_data.NO_LINKS and forever.is_forever(mega_data.REGION):
                    message += f"[Undermine link]({forever.undermine_link(mega_data.REGION, connected_id, auction['itemID'])})\n"
                if not mega_data.NO_LINKS:
                    message += f"[{link_label}]({link_url})\n"
                if not mega_data.NO_LINKS and not forever.is_forever(mega_data.REGION):
                    message += f"[Saddlebag link](https://saddlebagexchange.com/wow/item-data/{saddlebag_link_id})\n"
                    message += f"[Where to Sell](https://saddlebagexchange.com/wow/export-search?itemId={saddlebag_link_id})\n"
                # Add price info, if available
                price_type = (
                    "bid_prices" if "bid_prices" in auction else "buyout_prices"
                )
                message += f"`{price_type}`: {auction[price_type]}\n"

                # send alerts
                if auction not in self.alert_record and auction not in pending_alerts:
                    # # old method one message per item
                    # mega_data.send_discord_message(message)
                    embed_fields.append(
                        {
                            "name": embed_name,
                            "value": message,
                            "inline": True,
                        }
                    )
                    pending_alerts.append(auction)
                else:
                    print(f"Already sent this alert {auction}")

            sent = 0
            if self.running and len(embed_fields) != 0:
                # new embed method one message per realm
                desc = f"**region:** {mega_data.REGION}\n"
                desc += (
                    f"**realmID:** {clean_auctions[0]['realmID']} {is_russian_realm}\n"
                )
                desc += f"**realmNames:** {clean_auctions[0]['realmNames']}{suffix}"

                # split it up so message is not too long
                for chunk in split_list(embed_fields, 10):
                    if not self.running:
                        break
                    item_embed = create_embed(
                        f"{mega_data.REGION} SNIPE FOUND!", desc, chunk
                    )
                    mega_data.send_discord_embed(item_embed)
                    sent += len(chunk)
            self.alert_record.extend(pending_alerts[:sent])

        def check_token_price():
            try:
                # check if token price is below threshold durring commodity run
                if mega_data.TOKEN_PRICE:
                    token_price = mega_data.get_wow_token_price()
                    if (
                        self.running
                        and token_price
                        and token_price < mega_data.TOKEN_PRICE
                    ):
                        token_embed = create_embed(
                            f"WoW Token Alert - {mega_data.REGION}",
                            f"**Token Price:** {token_price:,} gold\n**Threshold:** {mega_data.TOKEN_PRICE:,} gold\n**Region:** {mega_data.REGION}",
                            [],
                        )
                        mega_data.send_discord_embed(token_embed)
            except Exception as e:
                print(f"Error checking token price: {e}")

        def clean_listing_data(auctions, connected_id):
            all_ah_buyouts = {}
            all_ah_bids = {}
            pet_ah_buyouts = {}
            pet_ah_bids = {}
            ilvl_ah_buyouts = []
            pet_ilvl_ah_buyouts = []

            if len(auctions) == 0:
                print(
                    f"no watched listings found on {connected_id} of {mega_data.REGION}"
                )
                return

            def add_price_to_dict(price, item_id, price_dict, is_pet=False):
                if forever.is_forever(mega_data.REGION) and (
                    price is None or price <= 0
                ):
                    return
                if is_pet:
                    if price < mega_data.DESIRED_PETS[item_id] * 10000:
                        if item_id not in price_dict:
                            price_dict[item_id] = [price / 10000]
                        elif price / 10000 not in price_dict[item_id]:
                            price_dict[item_id].append(price / 10000)
                elif price < mega_data.DESIRED_ITEMS[item_id] * 10000:
                    # Keep copper precision in Forever display prices, after matching.
                    display_price = (
                        round(price / 10000, 4)
                        if forever.is_forever(mega_data.REGION)
                        else price / 10000
                    )
                    if item_id not in price_dict:
                        price_dict[item_id] = [display_price]
                    elif display_price not in price_dict[item_id]:
                        price_dict[item_id].append(display_price)

            for item in auctions:
                item_id = item["item"]["id"]

                # regular items
                if item_id in mega_data.DESIRED_ITEMS and item_id != 82800:
                    price = 10000000 * 10000

                    if "bid" in item and mega_data.SHOW_BIDPRICES == "true":
                        price = (
                            forever.unit_price(item, "bid")
                            if forever.is_forever(mega_data.REGION)
                            else item["bid"]
                        )
                        add_price_to_dict(price, item_id, all_ah_bids)

                    if "buyout" in item:
                        price = (
                            forever.unit_price(item, "buyout")
                            if forever.is_forever(mega_data.REGION)
                            else item["buyout"]
                        )
                        add_price_to_dict(price, item_id, all_ah_buyouts)

                    if "unit_price" in item:
                        price = (
                            forever.unit_price(item, "unit_price")
                            if forever.is_forever(mega_data.REGION)
                            else item["unit_price"]
                        )
                        add_price_to_dict(price, item_id, all_ah_buyouts)

                # all caged battle pets have item id 82800
                elif item_id == 82800:
                    # desired pets
                    if item["item"]["pet_species_id"] in mega_data.DESIRED_PETS:
                        pet_id = item["item"]["pet_species_id"]
                        price = 10000000 * 10000

                        if "bid" in item and mega_data.SHOW_BIDPRICES == "true":
                            price = item["bid"]
                            add_price_to_dict(price, pet_id, pet_ah_bids, is_pet=True)

                        if "buyout" in item:
                            price = item["buyout"]
                            add_price_to_dict(
                                price, pet_id, pet_ah_buyouts, is_pet=True
                            )

                    # desired pet ilvl items
                    if item["item"]["pet_species_id"] in [
                        pet["petID"] for pet in mega_data.DESIRED_PET_ILVL_LIST
                    ]:
                        pet_ilvl_item_info = check_pet_ilvl_stats(
                            item,
                            mega_data.DESIRED_PET_ILVL_LIST,
                        )
                        if pet_ilvl_item_info:
                            pet_ilvl_ah_buyouts.append(pet_ilvl_item_info)

                # ilvl snipe items
                if (
                    mega_data.DESIRED_ILVL_ITEMS
                    and item_id in mega_data.DESIRED_ILVL_ITEMS["item_ids"]
                ):
                    ilvl_item_info = check_tertiary_stats_generic(
                        item,
                        mega_data.socket_ids,
                        mega_data.leech_ids,
                        mega_data.avoidance_ids,
                        mega_data.speed_ids,
                        mega_data.ilvl_addition,
                        mega_data.DESIRED_ILVL_ITEMS,
                        mega_data.min_ilvl,
                    )
                    if ilvl_item_info:
                        ilvl_ah_buyouts.append(ilvl_item_info)

                for desired_ilvl_item in mega_data.DESIRED_ILVL_LIST:
                    if item_id in desired_ilvl_item["item_ids"]:
                        ilvl_item_info = check_tertiary_stats_generic(
                            item,
                            mega_data.socket_ids,
                            mega_data.leech_ids,
                            mega_data.avoidance_ids,
                            mega_data.speed_ids,
                            mega_data.ilvl_addition,
                            desired_ilvl_item,
                            desired_ilvl_item["ilvl"],
                        )
                        if ilvl_item_info:
                            ilvl_ah_buyouts.append(ilvl_item_info)

            if not (
                all_ah_buyouts
                or all_ah_bids
                or pet_ah_buyouts
                or pet_ah_bids
                or ilvl_ah_buyouts
                or pet_ilvl_ah_buyouts
            ):
                print(
                    f"no listings found matching desires on {connected_id} of {mega_data.REGION}"
                )
                return
            else:
                print(f"Found matches on {connected_id} of {mega_data.REGION}!!!")
                return format_alert_messages(
                    all_ah_buyouts,
                    all_ah_bids,
                    connected_id,
                    pet_ah_buyouts,
                    pet_ah_bids,
                    list(ilvl_ah_buyouts),
                    pet_ilvl_ah_buyouts,
                )

        def check_tertiary_stats_generic(
            auction,
            socket_ids,
            leech_ids,
            avoidance_ids,
            speed_ids,
            ilvl_addition,
            DESIRED_ILVL_ITEMS,
            min_ilvl,
        ):
            if "bonus_lists" not in auction["item"]:
                return False

            def secondary_name_from_modifier_value(value):
                mapping = {
                    32: "crit",
                    36: "haste",
                    40: "versatility",
                    49: "mastery",
                }
                return mapping.get(int(value)) if isinstance(value, int) else None

            # Check for a modifier with type 9 and get its value (modifier 9 value equals required playerLevel)
            required_lvl = None
            for modifier in auction["item"].get("modifiers", []):
                if modifier["type"] == 9:
                    required_lvl = modifier["value"]
                    break

            # if no modifier["type"] == 9 found, use the base required level for report
            if not required_lvl:
                required_lvl = DESIRED_ILVL_ITEMS["base_required_levels"][
                    auction["item"]["id"]
                ]

            item_bonus_ids = set(auction["item"]["bonus_lists"])
            item_modifiers = auction["item"].get("modifiers", [])
            secondary_stats = []
            for modifier in item_modifiers:
                if modifier.get("type") in (29, 30):
                    name = secondary_name_from_modifier_value(modifier.get("value"))
                    if name and name not in secondary_stats:
                        secondary_stats.append(name)
            # look for intersection of bonus_ids and any other lists
            tertiary_stats = {
                "sockets": len(item_bonus_ids & socket_ids) != 0,
                "leech": len(item_bonus_ids & leech_ids) != 0,
                "avoidance": len(item_bonus_ids & avoidance_ids) != 0,
                "speed": len(item_bonus_ids & speed_ids) != 0,
            }

            desired_tertiary_stats = {
                "sockets": DESIRED_ILVL_ITEMS["sockets"],
                "leech": DESIRED_ILVL_ITEMS["leech"],
                "avoidance": DESIRED_ILVL_ITEMS["avoidance"],
                "speed": DESIRED_ILVL_ITEMS["speed"],
            }
            desired_secondary_stats = {
                "crit": DESIRED_ILVL_ITEMS.get("crit", False),
                "haste": DESIRED_ILVL_ITEMS.get("haste", False),
                "mastery": DESIRED_ILVL_ITEMS.get("mastery", False),
                "versatility": DESIRED_ILVL_ITEMS.get("versatility", False),
            }

            # if we're looking for sockets, leech, avoidance, or speed, skip if none of those are present
            # Check if any of the desired stats are True
            if any(desired_tertiary_stats):
                # Check if all the desired stats are present in the tertiary_stats
                for stat, desired in desired_tertiary_stats.items():
                    if desired and not tertiary_stats.get(stat, False):
                        return False
            if any(desired_secondary_stats.values()):
                present_secondary = set(secondary_stats)
                for stat, desired in desired_secondary_stats.items():
                    if desired and stat not in present_secondary:
                        return False

            # get ilvl: legacy (Saddlebag base + ilvl_addition) or post-midnight (resolver)
            if mega_data.USE_POST_MIDNIGHT_ILVL:
                ilvl = resolve_post_midnight_ilvl(
                    auction["item"]["id"],
                    auction["item"]["bonus_lists"],
                    required_lvl,
                    mega_data.bonuses_by_id,
                    mega_data.equippable_items,
                    mega_data.item_curves,
                    mega_data.item_squish_era,
                )
                if ilvl is None:
                    return False
            else:
                base_ilvl = DESIRED_ILVL_ITEMS["base_ilvls"][auction["item"]["id"]]
                ilvl_add = [
                    ilvl_addition[bonus_id]
                    for bonus_id in item_bonus_ids
                    if bonus_id in ilvl_addition.keys()
                ]
                if len(ilvl_add) > 0:
                    ilvl = base_ilvl + sum(ilvl_add)
                else:
                    ilvl = base_ilvl

            # skip if ilvl is too low
            if ilvl < min_ilvl:
                return False

            # skip if ilvl is too high
            if ilvl > DESIRED_ILVL_ITEMS["max_ilvl"]:
                return False

            # skip if required_lvl is too low
            if required_lvl < DESIRED_ILVL_ITEMS["required_min_lvl"]:
                return False

            # skip if required_lvl is too high
            if required_lvl > DESIRED_ILVL_ITEMS["required_max_lvl"]:
                return False

            # # skip if all DESIRED_ILVL_ITEMS["bonus_ids"] are not in item_bonus_ids
            # if DESIRED_ILVL_ITEMS["bonus_lists"] != [] and not all(
            #     bonus_id in item_bonus_ids
            #     for bonus_id in DESIRED_ILVL_ITEMS["bonus_lists"]
            # ):
            #     return False

            # skip no exact match
            if (
                DESIRED_ILVL_ITEMS["bonus_lists"] != []
                and DESIRED_ILVL_ITEMS["bonus_lists"] != [-1]
                and set(DESIRED_ILVL_ITEMS["bonus_lists"]) != set(item_bonus_ids)
            ):
                return False

            # if the bonus_lists is -1, then we need to check if the item has more than 3 bonus IDs
            # this is when someone wants an item at base stats with no level modifiers
            if DESIRED_ILVL_ITEMS["bonus_lists"] == [-1]:
                temp_bonus_ids = set(item_bonus_ids)
                # Remove all tertiary stat bonus IDs
                temp_bonus_ids -= socket_ids
                temp_bonus_ids -= leech_ids
                temp_bonus_ids -= avoidance_ids
                temp_bonus_ids -= speed_ids
                # If more than 3 bonus IDs remain, skip this item
                if len(temp_bonus_ids) > 3:
                    return False

                # some rare ids dont work like this, so we skip them
                bad_ids = [224637]
                if auction["item"]["id"] in bad_ids:
                    return False

            modifier_values = DESIRED_ILVL_ITEMS.get("modifier_values", [])
            if modifier_values:
                required_modifier_values = set(modifier_values)
                auction_modifier_values = set()
                for modifier in item_modifiers:
                    if "value" in modifier and isinstance(modifier["value"], int):
                        auction_modifier_values.add(modifier["value"])
                if required_modifier_values != auction_modifier_values:
                    return False

            modifier_objects = DESIRED_ILVL_ITEMS.get("modifier_objects", [])
            if modifier_objects:
                required_modifier_pairs = {
                    (int(mod["type"]), int(mod["value"]))
                    for mod in modifier_objects
                    if isinstance(mod, dict)
                    and isinstance(mod.get("type"), int)
                    and isinstance(mod.get("value"), int)
                }
                auction_modifier_pairs = {
                    (int(mod["type"]), int(mod["value"]))
                    for mod in item_modifiers
                    if isinstance(mod, dict)
                    and isinstance(mod.get("type"), int)
                    and isinstance(mod.get("value"), int)
                }
                if required_modifier_pairs != auction_modifier_pairs:
                    return False

            # if no buyout, use bid
            if "buyout" not in auction and "bid" in auction:
                auction["buyout"] = auction["bid"]

            # if we get through everything and still haven't skipped, add to matching
            buyout = round(auction["buyout"] / 10000, 2)
            if buyout > DESIRED_ILVL_ITEMS["buyout"]:
                return False
            else:
                print(
                    f"[MATCH MODIFIERS] item={auction['item']['id']} bonus_ids={sorted(list(item_bonus_ids))} "
                    f"modifiers={item_modifiers} secondary_final={secondary_stats}"
                )
                return {
                    "item_id": auction["item"]["id"],
                    "buyout": buyout,
                    "tertiary_stats": tertiary_stats,
                    "secondary_stats": secondary_stats,
                    "modifiers": item_modifiers,
                    "bonus_ids": item_bonus_ids,
                    "ilvl": ilvl,
                    "required_lvl": required_lvl,
                }

        def format_alert_messages(
            all_ah_buyouts,
            all_ah_bids,
            connected_id,
            pet_ah_buyouts,
            pet_ah_bids,
            ilvl_ah_buyouts,
            pet_ilvl_ah_buyouts,
        ):
            results = []
            realm_names = mega_data.get_realm_names(connected_id)
            for itemID, auction in all_ah_buyouts.items():
                # use instead of item name
                itemlink = create_oribos_exchange_item_link(
                    realm_names[0], itemID, mega_data.REGION
                )
                results.append(
                    results_dict(
                        auction,
                        itemlink,
                        connected_id,
                        realm_names,
                        itemID,
                        "itemID",
                        "buyout",
                    )
                )

            for petID, auction in pet_ah_buyouts.items():
                # use instead of item name
                itemlink = create_oribos_exchange_pet_link(
                    realm_names[0], petID, mega_data.REGION
                )
                results.append(
                    results_dict(
                        auction,
                        itemlink,
                        connected_id,
                        realm_names,
                        petID,
                        "petID",
                        "buyout",
                    )
                )

            for auction in ilvl_ah_buyouts:
                itemID = auction["item_id"]
                # use instead of item name
                itemlink = create_oribos_exchange_item_link(
                    realm_names[0], itemID, mega_data.REGION
                )
                results.append(
                    ilvl_results_dict(
                        auction,
                        itemlink,
                        connected_id,
                        realm_names,
                        itemID,
                        "itemID",
                        "buyout",
                    )
                )

            if mega_data.SHOW_BIDPRICES == "true":
                for itemID, auction in all_ah_bids.items():
                    # use instead of item name
                    itemlink = create_oribos_exchange_item_link(
                        realm_names[0], itemID, mega_data.REGION
                    )
                    results.append(
                        results_dict(
                            auction,
                            itemlink,
                            connected_id,
                            realm_names,
                            itemID,
                            "itemID",
                            "bid",
                        )
                    )

                for petID, auction in pet_ah_bids.items():
                    # use instead of item name
                    itemlink = create_oribos_exchange_pet_link(
                        realm_names[0], petID, mega_data.REGION
                    )
                    results.append(
                        results_dict(
                            auction,
                            itemlink,
                            connected_id,
                            realm_names,
                            petID,
                            "petID",
                            "bid",
                        )
                    )

            # Add new section for pet level snipes
            for auction in pet_ilvl_ah_buyouts:
                petID = auction["pet_species_id"]
                # use instead of item name
                itemlink = create_oribos_exchange_pet_link(
                    realm_names[0], petID, mega_data.REGION
                )
                results.append(
                    pet_ilvl_results_dict(
                        auction,
                        itemlink,
                        connected_id,
                        realm_names,
                        petID,
                        "petID",
                        "buyout",
                    )
                )

            # end of the line alerts go out from here
            return results

        def results_dict(
            auction, itemlink, connected_id, realm_names, id, idType, priceType
        ):
            auction.sort()
            minPrice = auction[0]
            return {
                "region": mega_data.REGION,
                "realmID": connected_id,
                "realmNames": realm_names,
                f"{idType}": id,
                "itemlink": (
                    forever.undermine_link(mega_data.REGION, connected_id, id)
                    if forever.is_forever(mega_data.REGION)
                    else itemlink
                ),
                "minPrice": minPrice,
                f"{priceType}_prices": json.dumps(auction),
            }

        def ilvl_results_dict(
            auction, itemlink, connected_id, realm_names, id, idType, priceType
        ):
            tertiary_stats = [
                stat for stat, present in auction["tertiary_stats"].items() if present
            ]
            return {
                "region": mega_data.REGION,
                "realmID": connected_id,
                "realmNames": realm_names,
                f"{idType}": id,
                "itemlink": itemlink,
                "minPrice": auction[priceType],
                f"{priceType}_prices": auction[priceType],
                "tertiary_stats": tertiary_stats,
                "secondary_stats": auction.get("secondary_stats", []),
                "modifiers": auction.get("modifiers", []),
                "bonus_ids": auction["bonus_ids"],
                "ilvl": auction["ilvl"],
                "required_lvl": auction["required_lvl"],
            }

        def pet_ilvl_results_dict(
            auction, itemlink, connected_id, realm_names, id, idType, priceType
        ):
            """Format pet level snipe results for alerts"""
            return {
                "region": mega_data.REGION,
                "realmID": connected_id,
                "realmNames": realm_names,
                f"{idType}": id,
                "itemlink": itemlink,
                "minPrice": auction["buyout"],
                f"{priceType}_prices": auction["buyout"],
                "pet_level": auction["current_level"],
                "quality": auction["quality"],
                "breed": auction["breed"],
            }

        def check_pet_ilvl_stats(item, desired_pet_list):
            """
            Check if a pet auction meets the desired level and price criteria

            Args:
                item (dict): Auction house item data from Blizzard API
                desired_pet_list (list): List of dictionaries containing desired pet criteria

            Returns:
                dict: Pet info if it matches criteria, None if it doesn't match
            """
            # Get the pet species ID from the item data
            pet_species_id = item["item"]["pet_species_id"]

            # Find matching desired pet entry
            desired_pet = next(
                (pet for pet in desired_pet_list if pet["petID"] == pet_species_id),
                None,
            )

            if not desired_pet:
                return None

            # Check if pet meets level requirement
            pet_level = item["item"].get("pet_level")
            if pet_level is None or pet_level < desired_pet["minLevel"]:
                return None

                # Check if quality meets requirement
            if item["item"]["pet_quality_id"] < desired_pet["minQuality"]:
                return None

            # Check if breed is excluded
            # https://www.warcraftpets.com/wow-pet-battles/breeds/
            # 4        14 are the best power
            # 5 15 are the best speed
            # 6 16 are the best health
            if item["item"]["pet_breed_id"] in desired_pet["excludeBreeds"]:
                return None

            # Check if price meets requirement (buyout price should be less than desired price)
            buyout = item.get("buyout")
            if buyout is None or buyout / 10000 > desired_pet["price"]:
                return None

            # If we get here, the pet matches all criteria
            return {
                "pet_species_id": pet_species_id,
                "current_level": item["item"]["pet_level"],
                "buyout": item["buyout"] / 10000,
                "quality": item["item"]["pet_quality_id"],
                "breed": item["item"]["pet_breed_id"],
            }

        #### MAIN ####
        def is_in_scan_window(
            current_min, last_upload_min, scan_time_min, scan_time_max
        ):
            """
            Check if current_min is within the scan window, handling minute wraparound (0-59).

            Args:
                current_min: Current minute (0-59)
                last_upload_min: Last upload minute (0-59)
                scan_time_min: Minutes before upload to start scanning (can be negative)
                scan_time_max: Minutes after upload to stop scanning

            Returns:
                bool: True if current_min is within the scan window
            """
            # Calculate the start and end of the scan window, wrapping around 0-59
            start_min = (last_upload_min + scan_time_min) % 60
            end_min = (last_upload_min + scan_time_max) % 60

            # Handle wraparound: if start > end, the range crosses the hour boundary
            if start_min <= end_min:
                # Normal range (no wraparound): e.g., 5 to 10
                return start_min <= current_min <= end_min
            else:
                # Wraparound range: e.g., 59 to 2 means [59, 0, 1, 2]
                return current_min >= start_min or current_min <= end_min

        def main():
            recovery_pool = (
                ThreadPoolExecutor(max_workers=2)
                if forever.is_forever(mega_data.REGION)
                else None
            )
            recovery_jobs = {}
            try:
                while self.running:
                    current_min = int(datetime.now().minute)

                    # refresh alerts 1 time per hour
                    if current_min == 1 and mega_data.REFRESH_ALERTS:
                        print(self.alert_record)
                        print("\n\nClearing Alert Record\n\n")
                        self.alert_record = []

                    matching_realms = [
                        realm["dataSetID"]
                        for realm in mega_data.get_upload_time_list()
                        if is_in_scan_window(
                            current_min,
                            realm["lastUploadMinute"],
                            mega_data.SCAN_TIME_MIN,
                            mega_data.SCAN_TIME_MAX,
                        )
                    ]
                    # mega wants extra alerts
                    if mega_data.EXTRA_ALERTS:
                        extra_alert_mins = json.loads(mega_data.EXTRA_ALERTS)
                        if current_min in extra_alert_mins:
                            matching_realms = [
                                realm["dataSetID"]
                                for realm in mega_data.get_upload_time_list()
                            ]

                    for feed, future in list(recovery_jobs.items()):
                        if future.done():
                            try:
                                future.result()
                            except Exception as error:
                                print(f"Forever recovery feed {feed} failed: {error}")
                            del recovery_jobs[feed]
                    if recovery_pool is not None:
                        for feed in mega_data.get_untracked_forever_feeds():
                            if feed not in recovery_jobs:
                                recovery_jobs[feed] = recovery_pool.submit(
                                    pull_single_realm_data, feed
                                )
                    matching_realms = [
                        feed for feed in matching_realms if feed not in recovery_jobs
                    ]
                    if matching_realms != []:
                        self.progress.emit("Sending alerts!")
                        pool = ThreadPoolExecutor(max_workers=mega_data.THREADS)
                        # Classic faction timers can select the same realm more than once.
                        for connected_id in dict.fromkeys(matching_realms):
                            pool.submit(pull_single_realm_data, connected_id)
                        pool.shutdown(wait=True)
                        release_free_memory()
                        # Short sleep between cycles; skipping processing speeds things up but may lead to more 429s
                        time.sleep(5)

                    else:
                        self.progress.emit(
                            f"The updates will come\non min {mega_data.format_upload_time_minutes()}\nof each hour."
                        )
                        up_mins = mega_data.get_upload_time_minutes()
                        wrap_note = ""
                        if 0 in up_mins:
                            wrap_note = (
                                " Note: an upload minute of 0 wraps the scan window (SCAN_TIME_MIN=-1) "
                                "to include minutes 59, 0, 1, 2, 3."
                            )
                        print(
                            "Blizzard API data only updates 1 time per hour. "
                            f"The updates will come on minute {mega_data.format_upload_time_minutes()} of each hour. "
                            f"{datetime.now()} is outside those upload minutes (local clock).{wrap_note}"
                        )
                        time.sleep(20)

            finally:
                if recovery_pool is not None:
                    recovery_pool.shutdown(wait=False, cancel_futures=True)
            self.progress.emit("Stopped alerts!")
            self.completed.emit(1)

        def main_single():
            # run everything once slow
            for connected_id in set(mega_data.WOW_SERVER_NAMES.values()):
                pull_single_realm_data(connected_id)

        def main_fast():
            self.progress.emit("Sending alerts!")
            # run everything once fast
            pool = ThreadPoolExecutor(max_workers=mega_data.THREADS)
            for connected_id in set(mega_data.WOW_SERVER_NAMES.values()):
                pool.submit(pull_single_realm_data, connected_id)
            pool.shutdown(wait=True)
            release_free_memory()

        self.progress.emit("Setting data and\nconfig variables!")
        print("Sleep 10 sec on start to avoid spamming the api")
        time.sleep(10)

        if not self.running:
            self.progress.emit("Stopped alerts!")
            self.completed.emit(1)
            return

        #### GLOBALS ####
        mega_data = utils.mega_data_setup.MegaData(
            self.path_to_data_files,
            self.path_to_desired_items,
            self.path_to_desired_pets,
            self.path_to_desired_ilvl_items,
            self.path_to_desired_ilvl_list,
        )

        if not self.running:
            self.progress.emit("Stopped alerts!")
            self.completed.emit(1)
            return

        # show details on run
        print(
            f"Blizzard API data only updates 1 time per hour.\n"
            + f"The updates for region '{mega_data.REGION}' for '{mega_data.FACTION}' faction AH will come on minute {mega_data.format_upload_time_minutes()} of each hour.\n"
            + f"{datetime.now()} may not be an upload minute (local clock). "
            + "But we will run once to get the current data so no one asks me about the waiting time.\n"
            + "After the first run we will trigger once per hour when the new data updates.\n"
            + f"Running {mega_data.THREADS} concurrent api calls\n"
            + f"checking for items {mega_data.DESIRED_ITEMS}\n"
            + f"or pets {mega_data.DESIRED_PETS}\n"
            + f"or ilvl items from list {mega_data.DESIRED_ILVL_LIST}\n"
            + f"or pet ilvl items from list {mega_data.DESIRED_PET_ILVL_LIST}\n"
        )

        # start app here
        if mega_data.DEBUG:
            mega_data.send_discord_message(
                "DEBUG MODE: starting mega alerts to run once and then exit operations"
            )
            # for debugging one realm at a time
            main_single()
        else:
            mega_data.send_discord_message(
                "🟢Starting mega alerts and scan all AH data instantly.🟢\n"
                + "🟢These first few messages might be old.🟢\n"
                + "🟢All future messages will release seconds after the new data is available.🟢"
            )
            time.sleep(1)

            if not self.running:
                self.progress.emit("Stopped alerts!")
                self.completed.emit(1)
                return

            # im sick of idiots asking me about the waiting time just run once on startup
            main_fast()

            if not self.running:
                self.progress.emit("Stopped alerts!")
                self.completed.emit(1)
                return

            # then run the main loop
            main()


if __name__ == "__main__":
    fun = Alerts()
    fun.run()
