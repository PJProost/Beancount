import os
import sys
import requests
import json
from typing import Tuple, Set, Dict
from beancount.loader import load_file
from beancount.core.amount import Amount
from beancount.core.data import Open, Commodity, Price, Transaction

# Not a beancount plugin, but a standalone script to fetch prices from the Alpha Vantage API and write them into your preferred beancount file.
# Adjust the variables below so the script can find your beancount file and write to your preferred price file.
# Set your Alpha Vantage API key via environment variable ALPHAVANTAGE_API_KEY
BEANCOUNT_FILE = "accounts.beancount"
PRICE_FILE = "prices.bean"
# Usage: python fetch_prices.py

STUB_API = False
STUB_DIR = "stubs"
API_KEY = os.environ.get("ALPHAVANTAGE_API_KEY", None) if not STUB_API else "demo"
API_URL = "https://www.alphavantage.co/query?function="
API_SIZE = "full"  # "compact" returns last 100 data points, "full" returns full-length time series

def call_api(function: str, params: str, symbol: str, attempt: int = 1) -> dict | None:
    if API_KEY == None:
        print(f"# Api key not set, unable to call API. Please set the ALPHAVANTAGE_API_KEY environment variable.")
        return None
    url = f"{API_URL}{function}{params}&outputsize={API_SIZE}&apikey={API_KEY}"
    if attempt == 1:
        print(f"    from {url.replace(API_KEY, "******")}")
    try:
        if STUB_API:
            stub_file_path = os.path.join(STUB_DIR, f"{function}.json")
            if not os.path.exists(stub_file_path):
                print(f"   Stub file {stub_file_path} does not exist, skipping API call for {symbol}.")
                return None
            with open(stub_file_path, "r") as stub_file:
                return json.load(stub_file)
        return requests.get(url).json()
    except Exception as ex:
        max_attempts = 3
        if isinstance(ex, requests.ConnectionError) and attempt < max_attempts:
            print(f"   Exception ({type(ex).__name__}) while calling API for {symbol} (attempt {attempt}/{max_attempts}), retrying. " + str(ex))
            return call_api(function, params, symbol, attempt + 1)
        print(f"   Exception ({type(ex).__name__}) while calling API for {symbol}, skipping. " + str(ex))
        return None

def is_expected_response(response: dict | None, tag: str) -> bool:
    if not response:
        return False
    if len(response) == 1:
        print(f"   Unexpected response: {json.dumps(response)}")
        return False
    if not response.get(tag):
        print(f"   Expected tag {tag} not part of response: {json.dumps(response)}")
        return False
    return True

def fetch_prices(symbol: str, api_symbol: str, base_currency: str, asset_class: str) -> set[Tuple[str,str]] | None:
    priceEntries = set()
    if asset_class == "crypto":
        response = call_api("DIGITAL_CURRENCY_DAILY", f"&symbol={api_symbol}&market={base_currency}", symbol)
        tag = "Time Series (Digital Currency Daily)"
        if not is_expected_response(response, tag) or not response:
            return None
        for day in response[tag]:
            priceEntries.add((day, f"{day} price {symbol} {response[tag][day][f"4. close"]} {base_currency}"))
    elif asset_class == "cash":
        response = call_api("FX_DAILY", f"&from_symbol={api_symbol}&to_symbol={base_currency}", symbol)
        tag = "Time Series FX (Daily)"
        if not is_expected_response(response, tag) or not response:
            return None
        for day in response[tag]:
            priceEntries.add((day, f"{day} price {symbol} {response[tag][day]["4. close"]} {base_currency}"))
    elif asset_class in ("etf", "stock"):
        response = call_api("TIME_SERIES_DAILY", f"&symbol={api_symbol}", symbol)
        tag = "Time Series (Daily)"
        if not is_expected_response(response, tag) or not response:
            return None
        for day in response[tag]:
            priceEntries.add((day, f"{day} price {symbol} {response[tag][day]["4. close"]} {base_currency}"))
    else:
        print(f"   Unknown asset-class {asset_class}, skipping. Correct the asset-class meta of commodity {symbol}, supported values are 'crypto', 'cash', 'etf', 'stock'.")
        return None
    return priceEntries

def main():
    if API_KEY == None:
        print(f"# Api key not set, unable to fetch prices. Please set the ALPHAVANTAGE_API_KEY environment variable.")
        return

    commodities: Set[str] = set() # {currency1, currency2, ...}
    asset_classes: Dict[str, str | None] = {} # [currency] = "stock|etf|crypto|cash"
    api_symbols: Dict[str, str | None] = {} # [currency] = "alphavantage-symbol"
    known_prices: Dict[str, Set[str]] = {} # [date] = {currency1, currency2, ...}

    new_prices = 0

    # Load Beancount file
    entries, errors, options_map = load_file(BEANCOUNT_FILE)
    base_currency = options_map.get("operating_currency", ["USD"])[0]

    # Build a mapping of commodity symbol to asset-class
    # Collect commodity symbols used in entries
    # Keep track of which prices are already in the file
    for entry in entries:
        # Build a mapping of commodity symbol to asset-class
        if isinstance(entry, Commodity):
            commodities.add(entry.currency)
            asset_classes[entry.currency] = entry.meta.get("asset-class") if entry.meta else None
            api_symbols[entry.currency] = entry.meta.get("alphavantage-symbol") if entry.meta else None

        # Collect commodity symbols used in entries
        if isinstance(entry, Open) and entry.currencies:
            for c in entry.currencies:
                commodities.add(c)
        if hasattr(entry, 'currency') and entry.currency: # type: ignore
            commodities.add(entry.currency) # type: ignore
        if isinstance(entry, Transaction):
            for posting in entry.postings:
                if isinstance(posting.units, Amount):
                    commodities.add(posting.units.currency)

        # Keep track of which prices are already in the file
        if isinstance(entry, Price):
            date = entry.date.isoformat()
            if not date in known_prices:
              known_prices[date] = set()
            known_prices[date].add(entry.currency)

    # Fetch prices for all used currencies
    # Write new prices to price file
    commodities.discard(base_currency)
    # For all used currencies
    for symbol in sorted(commodities):
        asset_class = asset_classes.get(symbol)
        api_symbol = api_symbols.get(symbol)
        if api_symbol is None or api_symbol == "":
            api_symbol = symbol
        if not asset_class:
            print(f"# No asset-class for {symbol}, skipping. Verify if the commodity has been defined and has the proper asset-class meta.")
            continue
        # Fetch prices
        print(f"# Fetching prices for {symbol}")
        price_entries = fetch_prices(symbol, api_symbol, base_currency, asset_class)
        if price_entries and len(price_entries) > 0:
            try:
                with open(PRICE_FILE, 'a', newline="\r\n") as f:
                    if not STUB_API:
                        f.write('\n');
                    for date, price_entry in sorted(price_entries, key=lambda x: x[0]):
                        # If price was previously added to price file, skip price
                        if (date in known_prices and symbol in known_prices[date]):
                            continue
                        # Write to price file
                        if STUB_API:
                            print(price_entry);
                        else:
                            try:
                                f.write('\n' + price_entry)
                                new_prices += 1
                            except Exception as ex:
                                print(f"   Exception while writing price entry {price_entry} for {symbol}, skipping. " + str(ex));
            except Exception as ex:
                print(f"   Exception while writing prices for {symbol}, skipping. " + str(ex));
    print(f"# Wrote {new_prices} new prices to {PRICE_FILE}");

if __name__ == "__main__":
    main()