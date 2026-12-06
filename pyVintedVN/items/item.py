import time
from datetime import datetime, timezone


class Item:
    """
    Represents a single item from Vinted.

    This class parses and stores various attributes of a Vinted item,
    such as id, title, brand, size, price, etc.

    Attributes:
        raw_data (dict): The raw data of the item as received from the API.
        id (str): The unique identifier of the item.
        title (str): The title of the item.
        brand_title (str): The brand of the item.
        size_title (str): The size of the item, or None if not available.
        currency (str): The currency code of the item's price.
        price (float): The price of the item.
        photo (str): The URL of the item's photo.
        url (str): The URL of the item on Vinted.
        created_at_ts (datetime): The timestamp when the item was created.
        raw_timestamp (int): The raw timestamp value from the API.
    """

    def __init__(self, data, locale=None):
        """
        Initialise un Item à partir des données de l'API svc-catalogue (sept. 2026).
        La marque et la taille sont désormais dans le bloc "item_box", l'URL est
        relative, et la date de mise en ligne n'est plus fournie.
        """
        self.raw_data = data
        self.id = data["id"]
        self.title = data["title"]

        item_box = data.get("item_box") or {}
        first_line = item_box.get("first_line")
        self.brand_title = data.get("brand_title") or (
            first_line if first_line and first_line != self.title else None
        )
        size = data.get("size_title")
        if not size:
            second_line = item_box.get("second_line") or ""
            size = second_line.split(" · ")[0] if " · " in second_line else None
        self.size_title = size

        price = data.get("price") or {}
        if isinstance(price, dict):
            self.currency = price.get("currency_code", "EUR")
            self.price = price.get("amount")
        else:
            self.currency = data.get("currency", "EUR")
            self.price = price
        self.photo = (data.get("photo") or {}).get("url")

        url = data.get("url") or f"/items/{data['id']}"
        if url.startswith("/") and locale:
            url = f"https://{locale}{url}"
        self.url = url
        self.buy_url = (
            self.url.split("items")[0]
            + "transaction/buy/new?source_screen=item&transaction%5Bitem_id%5D="
            + str(data["id"])
        )

        # Plus de date de mise en ligne : on utilise une vraie date si elle existe,
        # sinon l'heure où le bot voit l'annonce (le doublon est évité grâce à l'id).
        real_ts = ((data.get("photo") or {}).get("high_resolution") or {}).get("timestamp")
        self.has_real_timestamp = real_ts is not None
        self.raw_timestamp = real_ts if real_ts is not None else int(time.time())
        self.created_at_ts = datetime.fromtimestamp(self.raw_timestamp, tz=timezone.utc)

    def __eq__(self, other):
        """
        Compare this item with another one.

        Two items are considered the same if they have the same ID.

        Args:
            other (Item): The other item to compare with.

        Returns:
            bool: True if the items have the same ID, False otherwise.
        """
        if not isinstance(other, Item):
            return False
        return self.id == other.id

    def __hash__(self):
        """
        Return a hash value for this item.

        The hash is based on the item's ID, which allows items to be used
        as keys in dictionaries and elements in sets.

        Returns:
            int: A hash value for the item.
        """
        return hash(("id", self.id))

    def is_new_item(self, minutes=20):
        """
        Check if this item is newly listed.

        An item is considered new if it was created within the specified
        number of minutes from the current time.

        Args:
            minutes (int, optional): The number of minutes to consider an item as new.
                Defaults to 5.

        Returns:
            bool: True if the item is new, False otherwise.
        """
        if not self.has_real_timestamp:
            return True
        delta = datetime.now(timezone.utc) - self.created_at_ts
        return delta.total_seconds() < minutes * 60

    # Alias for backward compatibility
    isNewItem = is_new_item
