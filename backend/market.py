"""Simulated live market data.

No API key or network access is required: prices are generated with a
seeded random walk (one seed per symbol, so history is stable across
restarts) and then ticked live by a background thread.
"""

import hashlib
import math
import random
import threading
import time
from datetime import date, datetime, timedelta

# symbol -> (company name, sector, currency, base price, daily volatility)
UNIVERSE = {
    "AAPL": ("Apple Inc.", "Technology", "USD", 227.0, 0.016),
    "MSFT": ("Microsoft Corp.", "Technology", "USD", 428.0, 0.014),
    "NVDA": ("NVIDIA Corp.", "Technology", "USD", 131.0, 0.028),
    "AMZN": ("Amazon.com Inc.", "Consumer", "USD", 197.0, 0.017),
    "GOOGL": ("Alphabet Inc.", "Technology", "USD", 166.0, 0.016),
    "META": ("Meta Platforms", "Technology", "USD", 585.0, 0.020),
    "TSLA": ("Tesla Inc.", "Automotive", "USD", 248.0, 0.030),
    "AVGO": ("Broadcom Inc.", "Technology", "USD", 172.0, 0.018),
    "JPM": ("JPMorgan Chase", "Finance", "USD", 218.0, 0.013),
    "V": ("Visa Inc.", "Finance", "USD", 290.0, 0.011),
    "WMT": ("Walmart Inc.", "Consumer", "USD", 92.0, 0.012),
    "RELIANCE": ("Reliance Industries", "Energy", "INR", 2985.0, 0.014),
    "TCS": ("Tata Consultancy Svcs", "Technology", "INR", 4120.0, 0.013),
    "INFY": ("Infosys Ltd.", "Technology", "INR", 1850.0, 0.015),
    "HDFCBANK": ("HDFC Bank Ltd.", "Finance", "INR", 1680.0, 0.012),
    "ITC": ("ITC Ltd.", "Consumer", "INR", 510.0, 0.010),
    "SBIN": ("State Bank of India", "Finance", "INR", 810.0, 0.016),
    "TATAMOTORS": ("Tata Motors (Passenger Vehicles)", "Automotive", "INR", 980.0, 0.020),
    "ADANIENT": ("Adani Enterprises", "Conglomerate", "INR", 3200.0, 0.022),
    "HINDUNILVR": ("Hindustan Unilever", "Consumer", "INR", 2450.0, 0.009),
    "AMD": ("Advanced Micro Devices", "Technology", "USD", 155.0, 0.024),
    "NFLX": ("Netflix Inc.", "Technology", "USD", 765.0, 0.018),
    "PLTR": ("Palantir Technologies", "Technology", "USD", 65.0, 0.030),
    "KO": ("Coca-Cola Co.", "Consumer", "USD", 63.0, 0.010),
    "XOM": ("Exxon Mobil Corp.", "Energy", "USD", 118.0, 0.013),
    "KOTAKBANK": ("Kotak Mahindra Bank", "Finance", "INR", 1850.0, 0.014),
    "AXISBANK": ("Axis Bank Ltd.", "Finance", "INR", 1220.0, 0.015),
    "BAJFINANCE": ("Bajaj Finance Ltd.", "Finance", "INR", 6900.0, 0.018),
    "SUNPHARMA": ("Sun Pharmaceutical", "Healthcare", "INR", 1720.0, 0.014),
    "TITAN": ("Titan Company Ltd.", "Consumer", "INR", 3350.0, 0.016),
    "COST": ("Costco Wholesale", "Consumer", "USD", 1049.0, 0.012),
    "UNH": ("UnitedHealth Group", "Healthcare", "USD", 342.0, 0.016),
    "JNJ": ("Johnson & Johnson", "Healthcare", "USD", 258.0, 0.010),
    "HD": ("Home Depot", "Consumer", "USD", 346.0, 0.014),
    "BRK-B": ("Berkshire Hathaway B", "Conglomerate", "USD", 561.0, 0.011),
    "MARUTI": ("Maruti Suzuki India", "Automotive", "INR", 13750.0, 0.016),
    "NTPC": ("NTPC Ltd.", "Energy", "INR", 318.0, 0.012),
    "POWERGRID": ("Power Grid Corp.", "Energy", "INR", 265.0, 0.010),
    "JSWSTEEL": ("JSW Steel Ltd.", "Metals", "INR", 1307.0, 0.018),
    "ADANIPORTS": ("Adani Ports & SEZ", "Conglomerate", "INR", 1873.0, 0.016),
}

# currency -> (country code, market label)
MARKETS = {"USD": ("US", "United States"), "INR": ("IN", "India (NSE)"),
           "JPY": ("JP", "Japan"), "CHF": ("CH", "Switzerland"),
           "SEK": ("SE", "Sweden"), "NOK": ("NO", "Norway")}

RANGES = {"1D": 1, "1W": 7, "1M": 30, "6M": 182, "1Y": 365, "5Y": 1825}
HISTORY_DAYS = 365 * 5 + 10


def _seed(symbol):
    return int(hashlib.md5(symbol.encode()).hexdigest()[:8], 16)


# --- Expanded universe (Phase 1): NIFTY-200-scale India + US-100 -----------
# Tickers beyond the curated core above get a deterministic simulated base
# price (real mode uses Yahoo prices, so this only affects offline sims).
_IN_EXTRA = [
    "ADANIGREEN", "ADANIGAS", "APOLLOHOSP", "ASIANPAINT", "AUBANK",
    "BAJAJ-AUTO", "BAJAJFINSV", "BALKRISIND", "BANDHANBNK", "BANKBARODA",
    "BEL", "BHARTIARTL", "BIOCON", "BOSCHLTD", "BPCL", "BRITANNIA",
    "CANBK", "CIPLA", "COALINDIA", "COFORGE", "COLPAL", "CONCOR",
    "COROMANDEL", "DABUR", "DIVISLAB", "DLF", "DRREDDY", "EICHERMOT",
    "ESCORTS", "GAIL", "GLENMARK", "GODREJCP", "GRASIM", "HAL",
    "HAVELLS", "HCLTECH", "HDFCLIFE", "HEROMOTOCO", "HINDALCO",
    "HINDPETRO", "ICICIBANK", "ICICIPRULI", "IDFCFIRSTB", "INDIGO",
    "INDUSINDBK", "IOC", "JINDALSTEL", "JIOFIN", "JSWENERGY", "LIC",
    "LT", "LTF", "LTIM", "LTTS", "M&M", "MAXHEALTH", "MCDOWELL-N", "MCX",
    "MOTHERSON", "MUTHOOTFIN", "NALCO", "NESTLEIND", "OFSS", "OIL",
    "ONGC", "PAGEIND", "PETRONET", "PIDILITE", "PNB", "PVRINOX", "RECLTD",
    "SBILIFE", "SHRIRAMFIN", "SIEMENS", "TATACHEM", "TATACOMM",
    "TATACONSUM", "TATAELXSI", "TATAPOWER", "TATASTEEL", "TECHM",
    "TORNTPHARM", "TRENT", "TVSMOTOR", "ULTRACEMCO", "UPL", "VEDL",
    "VOLTAS", "WIPRO", "ZYDUSLIFE", "ABCAPITAL", "ABFRL", "ALKEM",
    "AMBER", "ANGELONE", "APOLLOTYRE", "ASHOKLEY", "ASTRAL",
    "AUROPHARMA", "BALRAMCHIN", "BATAINDIA", "BDL", "BERGEPAINT",
    "BHEL", "BSE", "CAMS", "CANFINHOME", "CDSL", "CHOLAFIN", "CUMMINSIND",
    "EXIDEIND", "FEDERALBNK", "FINPIPE", "GUJGASLTD", "HINDCOPPER",
    "HONAUT", "HUDCO", "IDEA", "IDBI", "IEX", "INDHOTEL", "IPCALAB",
    "IRCTC", "IRFC", "JKCEMENT", "KRBL", "LAURUSLABS", "LICHSGFIN",
    "LODHA", "MANAPPURAM", "MARICO", "MFSL", "MOIL", "MOTILALOFS",
    "MRF", "NAVINFLUOR", "NCC", "NHPC", "NIACL", "NLCINDIA", "NMDC",
    "OBEROIRLTY", "PGHH", "PHOENIXLTD", "PNBHOUSING", "POLYCAB",
    "POONAWALLA", "PRAJIND", "PRESTIGE", "PTCINDIA", "RBLBANK", "RVNL",
    "SAIL", "SUNTV", "SUPREMEIND", "SUZLON", "SYNGENE", "TRIDENT",
    "TTKPRESTIG", "UNIONBANK", "UNOMINDA", "VGUARD", "WELCORP",
    "WHIRLPOOL", "ZENSARTECH", "ZYDUSWELL", "CESC", "CGPOWER",
    "AARTIIND", "AWL", "BAJAJHLDG", "CREDITACC", "DEEPAKNTR", "FSL",
    "GLAXO", "GMRINFRA", "HAPPSTMNDS", "INOXWIND", "JUBLFOOD", "KAYNES",
    "ZEEL",
]
_IN_META = {
    "ADANIGREEN": ("Adani Green Energy", "Energy"), "ADANIGAS": ("Adani Total Gas", "Energy"),
    "APOLLOHOSP": ("Apollo Hospitals", "Healthcare"), "ASIANPAINT": ("Asian Paints", "Consumer"),
    "AUBANK": ("AU Small Finance Bank", "Finance"), "BAJAJ-AUTO": ("Bajaj Auto", "Automotive"),
    "BAJAJFINSV": ("Bajaj Finserv", "Finance"), "BALKRISIND": ("Balkrishna Industries", "Automotive"),
    "BANDHANBNK": ("Bandhan Bank", "Finance"), "BANKBARODA": ("Bank of Baroda", "Finance"),
    "BEL": ("Bharat Electronics", "Industrials"), "BHARTIARTL": ("Bharti Airtel", "Telecom"),
    "BIOCON": ("Biocon", "Healthcare"), "BOSCHLTD": ("Bosch Ltd.", "Automotive"),
    "BPCL": ("Bharat Petroleum", "Energy"), "BRITANNIA": ("Britannia Industries", "Consumer"),
    "CANBK": ("Canara Bank", "Finance"), "CIPLA": ("Cipla Ltd.", "Healthcare"),
    "COALINDIA": ("Coal India", "Energy"), "COFORGE": ("Coforge Ltd.", "Technology"),
    "COLPAL": ("Colgate-Palmolive India", "Consumer"), "CONCOR": ("Container Corp.", "Logistics"),
    "COROMANDEL": ("Coromandel Intl.", "Chemicals"), "DABUR": ("Dabur India", "Consumer"),
    "DIVISLAB": ("Divi's Laboratories", "Healthcare"), "DLF": ("DLF Ltd.", "Realty"),
    "DRREDDY": ("Dr Reddy's Labs", "Healthcare"), "EICHERMOT": ("Eicher Motors", "Automotive"),
    "ESCORTS": ("Escorts Kubota", "Automotive"), "GAIL": ("GAIL India", "Energy"),
    "GLENMARK": ("Glenmark Pharma", "Healthcare"), "GODREJCP": ("Godrej Consumer", "Consumer"),
    "GRASIM": ("Grasim Industries", "Conglomerate"), "HAL": ("Hindustan Aeronautics", "Industrials"),
    "HAVELLS": ("Havells India", "Consumer"), "HCLTECH": ("HCLTech Ltd.", "Technology"),
    "HDFCLIFE": ("HDFC Life Insurance", "Finance"), "HEROMOTOCO": ("Hero MotoCorp", "Automotive"),
    "HINDALCO": ("Hindalco Industries", "Metals"), "HINDPETRO": ("Hindustan Petroleum", "Energy"),
    "ICICIBANK": ("ICICI Bank", "Finance"), "ICICIPRULI": ("ICICI Prudential Life", "Finance"),
    "IDFCFIRSTB": ("IDFC First Bank", "Finance"), "INDIGO": ("InterGlobe Aviation (IndiGo)", "Logistics"),
    "INDUSINDBK": ("IndusInd Bank", "Finance"), "IOC": ("Indian Oil Corp.", "Energy"),
    "JINDALSTEL": ("Jindal Steel & Power", "Metals"), "JIOFIN": ("Jio Financial Svcs", "Finance"),
    "JSWENERGY": ("JSW Energy", "Energy"), "LIC": ("Life Insurance Corp.", "Finance"),
    "LT": ("Larsen & Toubro", "Infrastructure"), "LTF": ("L&T Finance", "Finance"),
    "LTIM": ("LTIMindtree", "Technology"), "LTTS": ("L&T Technology Svcs", "Technology"),
    "M&M": ("Mahindra & Mahindra", "Automotive"), "MAXHEALTH": ("Max Healthcare", "Healthcare"),
    "MCDOWELL-N": ("United Spirits", "Consumer"), "MCX": ("MCX India", "Finance"),
    "MOTHERSON": ("Samvardhana Motherson", "Automotive"), "MUTHOOTFIN": ("Muthoot Finance", "Finance"),
    "NALCO": ("National Aluminium Co.", "Metals"), "NESTLEIND": ("Nestl� India", "Consumer"),
    "OFSS": ("Oracle Financial Svcs", "Technology"), "OIL": ("Oil India", "Energy"),
    "ONGC": ("Oil & Natural Gas Corp.", "Energy"), "PAGEIND": ("Page Industries", "Consumer"),
    "PETRONET": ("Petronet LNG", "Energy"), "PIDILITE": ("Pidilite Industries", "Chemicals"),
    "PNB": ("Punjab National Bank", "Finance"), "PVRINOX": ("PVR INOX", "Media"),
    "RECLTD": ("REC Ltd.", "Finance"), "SBILIFE": ("SBI Life Insurance", "Finance"),
    "SHRIRAMFIN": ("Shriram Finance", "Finance"), "SIEMENS": ("Siemens Ltd.", "Industrials"),
    "TATACHEM": ("Tata Chemicals", "Chemicals"), "TATACOMM": ("Tata Communications", "Telecom"),
    "TATACONSUM": ("Tata Consumer Products", "Consumer"), "TATAELXSI": ("Tata Elxsi", "Technology"),
    "TATAPOWER": ("Tata Power", "Energy"), "TATASTEEL": ("Tata Steel", "Metals"),
    "TECHM": ("Tech Mahindra", "Technology"), "TORNTPHARM": ("Torrent Pharma", "Healthcare"),
    "TRENT": ("Trent Ltd.", "Consumer"), "TVSMOTOR": ("TVS Motor Co.", "Automotive"),
    "ULTRACEMCO": ("UltraTech Cement", "Infrastructure"), "UPL": ("UPL Ltd.", "Chemicals"),
    "VEDL": ("Vedanta Ltd.", "Metals"), "VOLTAS": ("Voltas Ltd.", "Consumer"),
    "WIPRO": ("Wipro Ltd.", "Technology"), "ZYDUSLIFE": ("Zydus Lifesciences", "Healthcare"),
}
_US_EXTRA = [
    "ADBE", "CRM", "ORCL", "ACN", "CSCO", "INTC", "QCOM", "TXN", "AMGN",
    "AMAT", "ISRG", "BKNG", "ADI", "LRCX", "KLAC", "MRVL", "PANW", "SNPS",
    "CDNS", "REGN", "VRTX", "GILD", "NOW", "INTU", "ADP", "SHOP", "XYZ",
    "PYPL", "COIN", "HOOD", "GS", "MS", "BAC", "C", "WFC", "BLK", "SCHW",
    "PGR", "CB", "MET", "AXP", "GE", "CAT", "DE", "HON", "UNP", "UPS",
    "FDX", "LMT", "RTX", "BA", "MMM", "EMR", "ETN", "ITW", "LLY", "ABBV",
    "MRK", "PFE", "TMO", "ABT", "DHR", "BMY", "MDT", "CVX", "COP", "SLB",
    "EOG", "MPC", "OXY", "MCD", "SBUX", "NKE", "LOW", "TJX", "ABNB",
    "MAR", "RCL", "DAL",
]
_US_META = {
    "ADBE": ("Adobe Inc.", "Technology"), "CRM": ("Salesforce Inc.", "Technology"),
    "ORCL": ("Oracle Corp.", "Technology"), "ACN": ("Accenture plc", "Technology"),
    "CSCO": ("Cisco Systems", "Technology"), "INTC": ("Intel Corp.", "Technology"),
    "QCOM": ("Qualcomm Inc.", "Technology"), "TXN": ("Texas Instruments", "Technology"),
    "AMGN": ("Amgen Inc.", "Healthcare"), "AMAT": ("Applied Materials", "Technology"),
    "ISRG": ("Intuitive Surgical", "Healthcare"), "BKNG": ("Booking Holdings", "Consumer"),
    "ADI": ("Analog Devices", "Technology"), "LRCX": ("Lam Research", "Technology"),
    "KLAC": ("KLA Corp.", "Technology"), "MRVL": ("Marvell Technology", "Technology"),
    "PANW": ("Palo Alto Networks", "Technology"), "SNPS": ("Synopsys Inc.", "Technology"),
    "CDNS": ("Cadence Design", "Technology"), "REGN": ("Regeneron Pharma", "Healthcare"),
    "VRTX": ("Vertex Pharma", "Healthcare"), "GILD": ("Gilead Sciences", "Healthcare"),
    "NOW": ("ServiceNow Inc.", "Technology"), "INTU": ("Intuit Inc.", "Technology"),
    "ADP": ("Automatic Data Processing", "Technology"), "SHOP": ("Shopify Inc.", "Technology"),
    "XYZ": ("Block Inc.", "Finance"), "PYPL": ("PayPal Holdings", "Finance"),
    "COIN": ("Coinbase Global", "Finance"), "HOOD": ("Robinhood Markets", "Finance"),
    "GS": ("Goldman Sachs", "Finance"), "MS": ("Morgan Stanley", "Finance"),
    "BAC": ("Bank of America", "Finance"), "C": ("Citigroup Inc.", "Finance"),
    "WFC": ("Wells Fargo & Co.", "Finance"), "BLK": ("BlackRock Inc.", "Finance"),
    "SCHW": ("Charles Schwab", "Finance"), "PGR": ("Progressive Corp.", "Finance"),
    "CB": ("Chubb Ltd.", "Finance"), "MET": ("MetLife Inc.", "Finance"),
    "AXP": ("American Express", "Finance"), "GE": ("GE Aerospace", "Industrials"),
    "CAT": ("Caterpillar Inc.", "Industrials"), "DE": ("Deere & Co.", "Industrials"),
    "HON": ("Honeywell Intl.", "Industrials"), "UNP": ("Union Pacific", "Logistics"),
    "UPS": ("United Parcel Service", "Logistics"), "FDX": ("FedEx Corp.", "Logistics"),
    "LMT": ("Lockheed Martin", "Industrials"), "RTX": ("RTX Corp.", "Industrials"),
    "BA": ("Boeing Co.", "Industrials"), "MMM": ("3M Co.", "Industrials"),
    "EMR": ("Emerson Electric", "Industrials"), "ETN": ("Eaton Corp.", "Industrials"),
    "ITW": ("Illinois Tool Works", "Industrials"), "LLY": ("Eli Lilly & Co.", "Healthcare"),
    "ABBV": ("AbbVie Inc.", "Healthcare"), "MRK": ("Merck & Co.", "Healthcare"),
    "PFE": ("Pfizer Inc.", "Healthcare"), "TMO": ("Thermo Fisher Scientific", "Healthcare"),
    "ABT": ("Abbott Laboratories", "Healthcare"), "DHR": ("Danaher Corp.", "Healthcare"),
    "BMY": ("Bristol Myers Squibb", "Healthcare"), "MDT": ("Medtronic plc", "Healthcare"),
    "CVX": ("Chevron Corp.", "Energy"), "COP": ("ConocoPhillips", "Energy"),
    "SLB": ("SLB Ltd.", "Energy"), "EOG": ("EOG Resources", "Energy"),
    "MPC": ("Marathon Petroleum", "Energy"), "OXY": ("Occidental Petroleum", "Energy"),
    "MCD": ("McDonald's Corp.", "Consumer"), "SBUX": ("Starbucks Corp.", "Consumer"),
    "NKE": ("Nike Inc.", "Consumer"), "LOW": ("Lowe's Cos.", "Consumer"),
    "TJX": ("TJX Companies", "Consumer"), "ABNB": ("Airbnb Inc.", "Consumer"),
    "MAR": ("Marriott Intl.", "Consumer"), "RCL": ("Royal Caribbean", "Consumer"),
    "DAL": ("Delta Air Lines", "Logistics"), "DIS": ("Walt Disney Co.", "Media"),
    "CMCSA": ("Comcast Corp.", "Media"), "PM": ("Philip Morris Intl.", "Consumer"),
    "MO": ("Altria Group", "Consumer"), "PEP": ("PepsiCo Inc.", "Consumer"),
    "PG": ("Procter & Gamble", "Consumer"), "PLD": ("Prologis Inc.", "Realty"),
    "AMT": ("American Tower", "Realty"), "EQIX": ("Equinix Inc.", "Realty"),
    "SPGI": ("S&P Global Inc.", "Finance"), "ICE": ("Intercontinental Exchange", "Finance"),
    "CME": ("CME Group Inc.", "Finance"), "MSCI": ("MSCI Inc.", "Finance"),
    "WDAY": ("Workday Inc.", "Technology"), "DDOG": ("Datadog Inc.", "Technology"),
    "CRWD": ("CrowdStrike Holdings", "Technology"), "SMCI": ("Super Micro Computer", "Technology"),
    "ARM": ("Arm Holdings", "Technology"), "ASML": ("ASML Holding", "Technology"),
    "DUK": ("Duke Energy", "Energy"), "SO": ("Southern Co.", "Energy"),
    "NEE": ("NextEra Energy", "Energy"), "AEP": ("American Electric Power", "Energy"),
    "EXC": ("Exelon Corp.", "Energy"), "SRE": ("Sempra", "Energy"),
}


def _expand_universe():
    for ticker in _IN_EXTRA:
        if ticker in UNIVERSE:
            continue
        name, sector = _IN_META.get(ticker, (ticker, "Other"))
        base = float(50 + (_seed(ticker) % 4000))
        vol = round(0.011 + (_seed(ticker + ":v") % 12) * 0.0012, 4)
        UNIVERSE[ticker] = (name, sector, "INR", base, vol)
    for ticker in _US_EXTRA:
        if ticker in UNIVERSE:
            continue
        name, sector = _US_META.get(ticker, (ticker, "Other"))
        base = float(20 + (_seed(ticker) % 900))
        vol = round(0.010 + (_seed(ticker + ":v") % 12) * 0.0013, 4)
        UNIVERSE[ticker] = (name, sector, "USD", base, vol)


_expand_universe()


def _load_extra_universe():
    """Merge generated universe_extra.json (NSE equities + S&P 500 tickers)
    into UNIVERSE. Missing/corrupt file is silently ignored (core list)."""
    try:
        import json as _json
        from pathlib import Path as _Path

        p = _Path(__file__).resolve().parent.parent / "universe_extra.json"
        if not p.exists():
            return
        data = _json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return
    for ticker, meta in (data or {}).items():
        if ticker in UNIVERSE:
            continue
        try:
            name, sector, currency = meta[0], meta[1], meta[2]
        except Exception:
            continue
        if currency == "INR":
            base = float(50 + (_seed(ticker) % 4000))
        else:
            base = float(20 + (_seed(ticker) % 900))
        vol = round(0.011 + (_seed(ticker + ":v") % 12) * 0.0012, 4)
        UNIVERSE[ticker] = (name or ticker, sector or "Other", currency, base, vol)


_load_extra_universe()

# --- Non-equity assets (v1.43): crypto, forex, futures, indices -----------
# App symbols are URL-safe; Yahoo mapping lives in realdata.YAHOO_OVERRIDES /
# INDEX_OPTIONS. Same (name, sector, currency, base, vol) tuple shape.
_ASSETS = {
    # Crypto (USD)
    "BTCUSD": ("Bitcoin / USD", "Crypto", "USD", 97000.0, 0.035),
    "ETHUSD": ("Ethereum / USD", "Crypto", "USD", 3400.0, 0.040),
    "SOLUSD": ("Solana / USD", "Crypto", "USD", 190.0, 0.050),
    "XRPUSD": ("XRP / USD", "Crypto", "USD", 2.4, 0.050),
    "ADAUSD": ("Cardano / USD", "Crypto", "USD", 0.95, 0.050),
    "DOGEUSD": ("Dogecoin / USD", "Crypto", "USD", 0.39, 0.060),
    "BNBUSD": ("BNB / USD", "Crypto", "USD", 690.0, 0.040),
    "LINKUSD": ("Chainlink / USD", "Crypto", "USD", 22.0, 0.050),
    "LTCUSD": ("Litecoin / USD", "Crypto", "USD", 105.0, 0.040),
    "BCHUSD": ("Bitcoin Cash / USD", "Crypto", "USD", 450.0, 0.045),
    "DOTUSD": ("Polkadot / USD", "Crypto", "USD", 7.0, 0.050),
    "AVAXUSD": ("Avalanche / USD", "Crypto", "USD", 38.0, 0.055),
    "NEARUSD": ("Near Protocol / USD", "Crypto", "USD", 5.2, 0.055),
    "ATOMUSD": ("Cosmos / USD", "Crypto", "USD", 6.8, 0.050),
    "TRXUSD": ("Tron / USD", "Crypto", "USD", 0.27, 0.045),
    "XLMUSD": ("Stellar / USD", "Crypto", "USD", 0.45, 0.050),
    "HBARUSD": ("Hedera / USD", "Crypto", "USD", 0.30, 0.050),
    "FILUSD": ("Filecoin / USD", "Crypto", "USD", 5.4, 0.055),
    "AAVEUSD": ("Aave / USD", "Crypto", "USD", 320.0, 0.060),
    "UNIUSD": ("Uniswap / USD", "Crypto", "USD", 13.0, 0.055),
    "ETCUSD": ("Ethereum Classic / USD", "Crypto", "USD", 28.0, 0.050),
    "VETUSD": ("VeChain / USD", "Crypto", "USD", 0.05, 0.055),
    # Forex
    "EURUSD": ("Euro / USD", "Forex", "USD", 1.08, 0.005),
    "GBPUSD": ("Pound / USD", "Forex", "USD", 1.27, 0.006),
    "USDJPY": ("USD / Yen", "Forex", "JPY", 155.0, 0.006),
    "AUDUSD": ("Aussie / USD", "Forex", "USD", 0.65, 0.007),
    "USDCHF": ("USD / Franc", "Forex", "CHF", 0.88, 0.005),
    "USDCAD": ("USD / CAD", "Forex", "USD", 1.40, 0.006),
    "USDINR": ("USD / Rupee", "Forex", "INR", 86.0, 0.003),
    "NZDUSD": ("Kiwi / USD", "Forex", "USD", 0.59, 0.007),
    "EURGBP": ("Euro / Pound", "Forex", "USD", 0.85, 0.005),
    "EURJPY": ("Euro / Yen", "Forex", "JPY", 170.0, 0.007),
    "GBPJPY": ("Pound / Yen", "Forex", "JPY", 195.0, 0.008),
    "USDSEK": ("USD / Krona (SE)", "Forex", "SEK", 10.4, 0.007),
    "USDNOK": ("USD / Krone (NO)", "Forex", "NOK", 10.8, 0.008),
    # Futures (front month, Yahoo =F symbols)
    "ES1": ("E-mini S&P 500 Fut", "Futures", "USD", 6000.0, 0.012),
    "NQ1": ("E-mini Nasdaq-100 Fut", "Futures", "USD", 21000.0, 0.016),
    "YM1": ("E-mini Dow Fut", "Futures", "USD", 44000.0, 0.012),
    "GC1": ("Gold Fut", "Futures", "USD", 2650.0, 0.012),
    "SI1": ("Silver Fut", "Futures", "USD", 31.0, 0.020),
    "CL1": ("Crude Oil Fut", "Futures", "USD", 71.0, 0.025),
    "BZ1": ("Brent Crude Fut", "Futures", "USD", 74.0, 0.025),
    "NG1": ("Natural Gas Fut", "Futures", "USD", 3.2, 0.040),
    "HG1": ("Copper Fut", "Futures", "USD", 4.1, 0.020),
    "ZC1": ("Corn Fut", "Futures", "USD", 440.0, 0.015),
    # MCX futures (Yahoo .NS continuous tickers, best-effort)
    "MCXGOLD": ("MCX Gold Fut", "Futures", "INR", 13200.0, 0.010),
    "MCXSILVER": ("MCX Silver Fut", "Futures", "INR", 155000.0, 0.018),
    "MCXCRUDE": ("MCX Crude Oil Fut", "Futures", "INR", 5800.0, 0.025),
    "MCXNGAS": ("MCX Natural Gas Fut", "Futures", "INR", 260.0, 0.040),
    "MCXCOPPER": ("MCX Copper Fut", "Futures", "INR", 920.0, 0.018),
    # Indices
    "NIFTY": ("NIFTY 50 Index", "Indices", "INR", 26100.0, 0.008),
    "BANKNIFTY": ("NIFTY Bank Index", "Indices", "INR", 55000.0, 0.011),
    "SENSEX": ("BSE SENSEX Index", "Indices", "INR", 85500.0, 0.008),
    "SPX": ("S&P 500 Index", "Indices", "USD", 6000.0, 0.012),
    "NDX": ("Nasdaq Composite Index", "Indices", "USD", 21000.0, 0.016),
    "DJI": ("Dow Jones Index", "Indices", "USD", 44000.0, 0.011),
    "VIX": ("CBOE Volatility Index", "Indices", "USD", 15.0, 0.090),
}
for _sym, _meta in _ASSETS.items():
    UNIVERSE.setdefault(_sym, _meta)

# --- ETFs (v1.46): broad-market, sector and thematic funds -----------------
_ETFS = {
    "SPY": ("SPDR S&P 500 ETF", "ETF", "USD", 600.0, 0.012),
    "VOO": ("Vanguard S&P 500 ETF", "ETF", "USD", 560.0, 0.012),
    "QQQ": ("Invesco QQQ Trust", "ETF", "USD", 590.0, 0.016),
    "DIA": ("SPDR Dow Jones ETF", "ETF", "USD", 440.0, 0.011),
    "IWM": ("iShares Russell 2000", "ETF", "USD", 220.0, 0.016),
    "VTI": ("Vanguard Total Stock", "ETF", "USD", 300.0, 0.012),
    "GLD": ("SPDR Gold Shares", "ETF", "USD", 270.0, 0.012),
    "SLV": ("iShares Silver Trust", "ETF", "USD", 31.0, 0.020),
    "GDX": ("VanEck Gold Miners", "ETF", "USD", 42.0, 0.020),
    "USO": ("United States Oil Fund", "ETF", "USD", 75.0, 0.025),
    "XLE": ("Energy Select Sector", "ETF", "USD", 92.0, 0.018),
    "XLF": ("Financial Select Sector", "ETF", "USD", 52.0, 0.014),
    "XLK": ("Technology Select Sector", "ETF", "USD", 240.0, 0.018),
    "XLV": ("Health Care Select", "ETF", "USD", 145.0, 0.011),
    "XBI": ("SPDR S&P Biotech", "ETF", "USD", 95.0, 0.025),
    "IBB": ("iShares Biotechnology", "ETF", "USD", 135.0, 0.018),
    "SMH": ("VanEck Semiconductor", "ETF", "USD", 260.0, 0.022),
    "ARKK": ("ARK Innovation ETF", "ETF", "USD", 55.0, 0.030),
    "EEM": ("iShares Emerging Mkts", "ETF", "USD", 45.0, 0.016),
    "INDA": ("iShares MSCI India", "ETF", "USD", 52.0, 0.015),
    "EWY": ("iShares MSCI S. Korea", "ETF", "USD", 70.0, 0.018),
    "FXI": ("iShares China Large-Cap", "ETF", "USD", 38.0, 0.020),
    "TLT": ("iShares 20Y Treasury", "ETF", "USD", 92.0, 0.010),
    "IEF": ("iShares 7-10Y Treasury", "ETF", "USD", 95.0, 0.008),
    "LQD": ("iShares Inv. Grade Corp", "ETF", "USD", 110.0, 0.007),
    "HYG": ("iShares High Yield Corp", "ETF", "USD", 79.0, 0.008),
    "VNQ": ("Vanguard Real Estate", "ETF", "USD", 92.0, 0.013),
    "SCHD": ("Schwab US Dividend", "ETF", "USD", 28.0, 0.010),
}
for _sym, _meta in _ETFS.items():
    UNIVERSE.setdefault(_sym, _meta)


def _daily_closes(symbol, days=HISTORY_DAYS):
    """Deterministic daily closes, generated backwards from today's price."""
    _, _, _, base, vol = UNIVERSE[symbol]
    rng = random.Random(_seed(symbol))
    closes = [base]
    for _ in range(days - 1):
        drift = rng.gauss(0.0002, vol)
        closes.append(max(closes[-1] / math.exp(drift), base * 0.05))
    closes.reverse()
    # Rescale so the last close is exactly the base price.
    factor = base / closes[-1]
    return [round(c * factor, 2) for c in closes]


# Process-wide cache for dated closes (identical series recur across engine
# instances/tests); keyed by a cheap series fingerprint.
_DATED_CLOSES_CACHE = {}
_BASKET_CACHE = {}


def _aggregate_bars(bars, agg):
    """Group daily bars into ISO-week or calendar-month bars."""
    if agg not in ("week", "month"):
        return bars
    groups = {}
    order = []
    for bar in bars:
        d = bar["date"]
        if agg == "month":
            key = d[:7]
        else:
            try:
                iso = datetime.strptime(d, "%Y-%m-%d").date().isocalendar()
                key = f"{iso[0]}-W{iso[1]:02d}"
            except ValueError:
                key = d
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(bar)
    out = []
    for key in order:
        g = groups[key]
        out.append({
            "date": g[0]["date"], "open": g[0]["open"],
            "high": max(b["high"] for b in g), "low": min(b["low"] for b in g),
            "close": g[-1]["close"], "volume": sum(b.get("volume", 0) for b in g),
        })
    return out


class MarketEngine:
    """Thread-safe live quotes with a background ticking thread."""

    # Minimum real-history length to replace simulated data (prediction
    # backtest needs ~340 sessions; 2y of Yahoo data is ~500).
    REAL_MIN_HISTORY = 340

    def __init__(self, tick_interval=3.0, mode="simulated", fetcher=None,
                 cache=None, cache_hours=12, on_tick=None, intraday_fetcher=None,
                 provider=None):
        """mode: "simulated" (default), "auto" (real data where available,
        simulated fallback per symbol), or "real" (raise if unavailable).
        fetcher: optional callable {symbol: currency} -> {symbol: rows}
        used instead of Yahoo Finance (mainly for tests).
        provider: optional data-provider plugin (see providers.py); when set,
        its fetch_daily() replaces the default Yahoo fetcher.
        cache: optional PriceCache; fresh cached history is applied
        instantly at startup without hitting the network."""
        if mode not in {"simulated", "auto", "real"}:
            raise ValueError(f"Unknown market mode: {mode!r}")
        self.mode = mode
        self.on_tick = on_tick  # optional callable run after each tick/refresh
        self._fetcher = fetcher
        self._provider = provider
        self._intraday_fetcher = intraday_fetcher
        self._intraday_cache = {}
        self._intraday_at = {}
        self._cache = cache
        self._cache_hours = cache_hours
        self._real_symbols = set()
        self._dates = {s: None for s in UNIVERSE}
        self._ohlc = {s: None for s in UNIVERSE}  # real OHLC rows when available
        self._defer_thread = None  # background stale-cache refresh, if any
        self._tick_count = 0
        self._basket_gen = 0  # bumped on tick/real-refresh; basket cache key
        self.tick_interval = tick_interval
        self._lock = threading.Lock()
        self._thread = None
        # Lazy per-symbol generation: with a multi-thousand-symbol universe,
        # eagerly generating 5y histories for every symbol at startup (and in
        # every test engine) is too slow. Closes/quotes build on first access.
        self._closes = {s: None for s in UNIVERSE}
        self._quotes = {}
        if mode != "simulated":
            self._load_real(raise_on_error=(mode == "real"))

    def _build_quote(self, symbol):
        """Build the simulated quote for a symbol (assumes lock held or
        single-threaded init). Sets closes[-1] to the quote price, matching
        the original eager-init behaviour."""
        if self._closes.get(symbol) is None:
            self._closes[symbol] = _daily_closes(symbol)
        closes = self._closes[symbol]
        name, sector, currency, base, _vol = UNIVERSE[symbol]
        rng = random.Random(_seed(symbol) ^ 0x5EED)
        prev_close = closes[-2]
        day_open = round(prev_close * (1 + rng.gauss(0, 0.004)), 2)
        price = round(day_open * (1 + rng.gauss(0, 0.006)), 2)
        now = datetime.now().isoformat(timespec="seconds")
        self._quotes[symbol] = {
            "symbol": symbol,
            "name": name,
            "sector": sector,
            "currency": currency,
            "price": price,
            "open": day_open,
            "prev_close": prev_close,
            "high": max(day_open, price),
            "low": min(day_open, price),
            "volume": rng.randint(900_000, 28_000_000),
            "updated_at": now,
            "source_timestamp": now,
            "received_at": now,
            "data_source": "Simulated",
        }
        closes[-1] = price
        return self._quotes[symbol]

    def _ensure_closes(self, symbol):
        """Return the symbol's closes, generating them (and its quote) on
        first use. Caller holds self._lock or is single-threaded."""
        if self._closes.get(symbol) is None:
            self._closes[symbol] = _daily_closes(symbol)
        if symbol not in self._quotes:
            self._build_quote(symbol)
        return self._closes[symbol]

    # -- real data ---------------------------------------------------------
    def _call_fetcher(self, period):
        from backend.realdata import fetch_all_daily

        sc = {s: UNIVERSE[s][2] for s in UNIVERSE}
        if self._provider is not None:
            try:
                return self._provider.fetch_daily(sc, period=period) or {}
            except TypeError:
                return self._provider.fetch_daily(sc) or {}
        fetcher = self._fetcher or fetch_all_daily
        try:
            return fetcher(sc, period=period) or {}
        except TypeError:
            return fetcher(sc) or {}

    def _load_real(self, raise_on_error=False, force_fetch=False, period=None):
        from backend.data_provenance import validate_ohlcv
        from backend.realdata import PERIOD

        period = period or PERIOD
        if self._cache is not None and not force_fetch:
            cached = self._cache.load_all(self.REAL_MIN_HISTORY)
            if cached:
                self._apply_real(cached)
                # Fresh enough? Skip the network entirely on startup.
                if all(not self._cache.is_stale(s, self._cache_hours) for s in cached):
                    return
                # Stale but usable: serve it now, refresh in the background
                # rather than blocking startup on a full Yahoo download.
                self._defer_thread = threading.Thread(
                    target=lambda: self._load_real(force_fetch=True),
                    daemon=True)
                self._defer_thread.start()
                return
        try:
            data = self._call_fetcher(period)
        except Exception:
            if raise_on_error and not self._real_symbols:
                raise
            return  # cached/simulated data already in place
        data = {
            str(symbol).upper(): rows for symbol, rows in (data or {}).items()
            if validate_ohlcv(rows)[0]
        }
        if self._cache is not None:
            try:
                self._cache.save_all(data)
            except Exception:
                pass  # cache is best-effort; live data still applies
        self._apply_real(data, merge=(period != PERIOD))

    def _apply_real(self, data, merge=False):
        from backend.data_provenance import validate_ohlcv

        with self._lock:
            for symbol, rows in (data or {}).items():
                symbol = str(symbol).upper()
                if symbol not in UNIVERSE or not rows:
                    continue
                valid, _errors = validate_ohlcv(rows)
                if not valid:
                    # A malformed provider response must never replace a good
                    # quote or enter the persistent price cache.
                    continue
                if symbol not in self._quotes:
                    self._build_quote(symbol)  # lazy quote baseline (lock held)
                def norm(r):
                    c = round(float(r["close"]), 2)
                    return {
                        "date": r["date"],
                        "open": round(float(r.get("open") or c), 2),
                        "high": round(float(r.get("high") or c), 2),
                        "low": round(float(r.get("low") or c), 2),
                        "close": c,
                        "volume": int(r.get("volume") or 0),
                    }

                if merge and symbol in self._real_symbols and self._dates.get(symbol):
                    by_date = dict(zip(self._dates[symbol], self._closes[symbol]))
                    by_ohlc = {r["date"]: r for r in (self._ohlc[symbol] or [])}
                    for r in rows:
                        by_date[r["date"]] = round(float(r["close"]), 2)
                        by_ohlc[r["date"]] = norm(r)
                    dates = sorted(by_date)
                    closes = [by_date[d] for d in dates]
                    ohlc_rows = [by_ohlc.get(
                        d, {"date": d, "open": by_date[d], "high": by_date[d],
                            "low": by_date[d], "close": by_date[d], "volume": 0})
                        for d in dates]
                    last, last_is_new = rows[-1], rows[-1]["date"] >= dates[-1]
                else:
                    if len(rows) < self.REAL_MIN_HISTORY:
                        continue
                    closes = [round(float(r["close"]), 2) for r in rows]
                    dates = [r["date"] for r in rows]
                    ohlc_rows = [norm(r) for r in rows]
                    last, last_is_new = rows[-1], True
                self._closes[symbol] = closes
                self._dates[symbol] = dates
                self._ohlc[symbol] = ohlc_rows
                if last_is_new:
                    q = self._quotes[symbol]
                    now = datetime.now().isoformat(timespec="seconds")
                    q.update({
                        "price": closes[-1],
                        "prev_close": closes[-2] if len(closes) > 1 else closes[-1],
                        "open": round(float(last.get("open") or closes[-1]), 2),
                        "high": round(max(float(last.get("high") or closes[-1]), closes[-1]), 2),
                        "low": round(min(float(last.get("low") or closes[-1]), closes[-1]), 2),
                        "volume": int(last.get("volume") or q["volume"]),
                        "updated_at": now,
                        "source_timestamp": str(last.get("date") or now),
                        "received_at": now,
                        "data_source": "Yahoo Finance (delayed)",
                    })
                self._real_symbols.add(symbol)
            self._basket_gen += 1

    def _refresh_real(self):
        """Fetch only the last ~10 days and merge them into history."""
        from backend.realdata import REFRESH_PERIOD

        try:
            self._load_real(force_fetch=True, period=REFRESH_PERIOD)
        except Exception:
            pass  # keep last good real quotes; next refresh retries

    @property
    def real_symbols(self):
        return sorted(self._real_symbols)

    # -- live ticking ---------------------------------------------------
    def start(self):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()
        return self._thread

    def _loop(self):
        while True:
            time.sleep(self.tick_interval)
            self.tick()
            self._tick_count += 1
            # Refresh real quotes about every minute (20 ticks x 3s) with a
            # short 10-day fetch; real symbols are not random-walked.
            if self._real_symbols and self._tick_count % 20 == 0:
                self._refresh_real()
            if self.on_tick is not None:
                try:
                    self.on_tick()
                except Exception:
                    pass  # a faulty callback must never kill the live loop

    def tick(self):
        """Advance simulated prices by one random-walk step (also used by
        tests). Real-data symbols are left untouched until refresh."""
        with self._lock:
            for symbol in UNIVERSE:
                self._ensure_closes(symbol)
                q = self._quotes[symbol]
                if symbol in self._real_symbols:
                    continue
                vol = UNIVERSE[symbol][4]
                q["price"] = round(max(q["price"] * math.exp(random.gauss(0, vol / 22)), 0.01), 2)
                q["high"] = max(q["high"], q["price"])
                q["low"] = min(q["low"], q["price"])
                q["volume"] += random.randint(0, 120_000)
                now = datetime.now().isoformat(timespec="seconds")
                q["updated_at"] = now
                q["source_timestamp"] = now
                q["received_at"] = now
                self._closes[symbol][-1] = q["price"]
            self._basket_gen += 1

    # -- queries ---------------------------------------------------------
    @staticmethod
    def symbols():
        return list(UNIVERSE)

    @staticmethod
    def sectors():
        return sorted({v[1] for v in UNIVERSE.values()})

    def has(self, symbol):
        return symbol in UNIVERSE

    def get(self, symbol):
        symbol = symbol.upper()
        if symbol not in UNIVERSE:
            return None
        with self._lock:
            self._ensure_closes(symbol)
            q = dict(self._quotes[symbol])
            q["sparkline"] = list(self._closes[symbol][-20:])
        q["change"] = round(q["price"] - q["prev_close"], 2)
        q["change_pct"] = round(q["change"] / q["prev_close"] * 100, 2) if q["prev_close"] else 0.0
        country, market = MARKETS.get(q["currency"], ("", q["currency"]))
        q["country"], q["market"] = country, market
        q["real"] = q["symbol"] in self._real_symbols
        return q

    def closes(self, symbol):
        """Copy of the full daily-close history for one symbol."""
        symbol = symbol.upper()
        if symbol not in UNIVERSE:
            return None
        with self._lock:
            self._ensure_closes(symbol)
            return list(self._closes[symbol])

    def dated_closes(self, symbol):
        """[(date_iso, close), ...] - real trading dates when available;
        for simulated data, the same calendar dates history() fabricates."""
        symbol = symbol.upper()
        closes = self.closes(symbol)
        if closes is None:
            return None
        cache_key = (symbol, len(closes), round(closes[-1], 2), round(sum(closes[::100]), 2))
        cached = _DATED_CLOSES_CACHE.get(cache_key)
        if cached is not None:
            return list(cached)
        dates = self._dates.get(symbol)
        if dates:
            result = list(zip(dates, closes))
        else:
            today = date.today()
            n = len(closes)
            result = [((today - timedelta(days=n - 1 - i)).isoformat(), c)
                      for i, c in enumerate(closes)]
        if len(_DATED_CLOSES_CACHE) >= 4096:
            _DATED_CLOSES_CACHE.pop(next(iter(_DATED_CLOSES_CACHE)))
        _DATED_CLOSES_CACHE[cache_key] = result
        return list(result)

    def dated_ohlc(self, symbol):
        """[(date, open, high, low, close), ...] full daily OHLC history,
        or None for unknown symbols. Used by OHLC-precision backtests."""
        symbol = symbol.upper()
        if symbol not in UNIVERSE:
            return None
        bars = self.ohlc(symbol, "5Y") or []
        return [(b["date"], b["open"], b["high"], b["low"], b["close"])
                for b in bars]

    def dated_ohlcv(self, symbol):
        """[(date, open, high, low, close, volume), ...] full daily OHLCV
        history, or None for unknown symbols. Used by OHLC backtests
        that need volume (e.g. VWAP strategies)."""
        symbol = symbol.upper()
        if symbol not in UNIVERSE:
            return None
        bars = self.ohlc(symbol, "5Y") or []
        return [(b["date"], b["open"], b["high"], b["low"], b["close"],
                 int(b.get("volume") or 0)) for b in bars]

    def peer_basket_dated(self, symbol):
        """[(date, close)] equal-weight peer basket (base 100) for a symbol's
        sector peers in the same market (excl. itself), on common dates.
        Returns (dated_or_None, peer_symbols)."""
        symbol = symbol.upper()
        if symbol not in UNIVERSE:
            return None, []
        sector, currency = UNIVERSE[symbol][1], UNIVERSE[symbol][2]
        peers = [s for s in UNIVERSE
                 if s != symbol and UNIVERSE[s][1] == sector
                 and UNIVERSE[s][2] == currency]
        if len(peers) < 2:
            return None, peers
        # Shared sector aggregate (all members incl. self, stride-capped at
        # 60 sampled members), cached per generation: per-date sums of
        # base-normalized closes. The self-excluded basket is then
        # (sum - self_norm) / (n - 1) per date - algebraically the same
        # equal-weight peer basket, at O(dates) per symbol instead of
        # O(peers x dates). Common dates are over all sampled members
        # (a superset constraint vs peers-only; identical for full histories).
        agg_key = ("sectoragg", sector, currency, self._basket_gen)
        agg = _BASKET_CACHE.get(agg_key)
        if agg is None:
            members = [s for s in UNIVERSE
                       if UNIVERSE[s][1] == sector and UNIVERSE[s][2] == currency]
            sampled = members
            if len(members) > 60:
                stride = (len(members) + 59) // 60
                sampled = members[::stride]
            maps = {p: dict(self.dated_closes(p) or []) for p in sampled}
            common = sorted(set.intersection(*[set(m) for m in maps.values()])) if maps else []
            if len(common) >= 340:
                base = {p: maps[p][common[0]] for p in sampled}
                sums = [sum(maps[p][d] / base[p] for p in sampled) for d in common]
                agg = (common, sums, base, sampled)
            else:
                agg = (common, [], {}, sampled)
            if len(_BASKET_CACHE) >= 1024:
                _BASKET_CACHE.pop(next(iter(_BASKET_CACHE)))
            _BASKET_CACHE[agg_key] = agg
        common, sums, base, sampled = agg
        if len(common) < 340:  # prediction needs ~340 sessions minimum
            return None, peers
        if symbol in base and len(sampled) > 1:
            self_map = dict(self.dated_closes(symbol) or [])
            n = len(sampled)
            dated = [(d, round((sums[i] - self_map[d] / base[symbol]) / (n - 1) * 100, 4))
                     for i, d in enumerate(common) if d in self_map]
        else:
            dated = [(d, round(sums[i] / len(sampled) * 100, 4))
                     for i, d in enumerate(common)]
        if len(dated) < 340:
            return None, peers
        return dated, peers

    def country_basket_dated(self, country):
        """Equal-weight basket (base 100) of ALL symbols in a country
        market (US/IN), on common dates. Returns dated list or None."""
        symbols = [s for s in UNIVERSE
                   if MARKETS[UNIVERSE[s][2]][0] == country.upper()]
        if len(symbols) < 2:
            return None
        cache_key = ("country", country.upper(), self._basket_gen)
        if cache_key in _BASKET_CACHE:
            return list(_BASKET_CACHE[cache_key])
        maps = {p: dict(self.dated_closes(p)) for p in symbols}
        common = sorted(set.intersection(*[set(m) for m in maps.values()]))
        if len(common) < 340:
            return None
        base = {p: maps[p][common[0]] for p in symbols}
        dated = [(d, round(sum(maps[p][d] / base[p] for p in symbols)
                            / len(symbols) * 100, 4)) for d in common]
        if len(_BASKET_CACHE) >= 1024:
            _BASKET_CACHE.pop(next(iter(_BASKET_CACHE)))
        _BASKET_CACHE[cache_key] = dated
        return list(dated)

    def peer_basket_closes(self, symbol):
        """Equal-weight peer-basket closes (base 100); see peer_basket_dated."""
        dated, peers = self.peer_basket_dated(symbol)
        return ([c for _, c in dated] if dated else None), peers

    def list_all(self, query="", sort="change_pct", order="desc", market="ALL"):
        q = (query or "").strip().upper()
        market = (market or "ALL").strip().upper()
        rows = [
            self.get(s)
            for s in UNIVERSE
            if (not q or q in s or q in UNIVERSE[s][0].upper())
            and (market == "ALL" or MARKETS[UNIVERSE[s][2]][0] == market)
        ]
        reverse = order != "asc"
        key = sort if sort in {"change_pct", "change", "price", "name", "symbol", "volume"} else "change_pct"
        rows.sort(key=lambda r: r[key], reverse=reverse)
        return rows

    def intraday_bars(self, symbol):
        """Today's 5m bars for real-mode symbols (60s cache), else None."""
        import time as _time

        symbol = symbol.upper()
        if symbol not in self._real_symbols:
            return None
        now = _time.time()
        if symbol in self._intraday_cache and now - self._intraday_at.get(symbol, 0) < 60:
            return self._intraday_cache[symbol]
        from backend.realdata import fetch_intraday

        fetcher = self._intraday_fetcher or fetch_intraday
        try:
            data = fetcher({symbol: UNIVERSE[symbol][2]}) or {}
        except Exception:
            return self._intraday_cache.get(symbol)
        rows = data.get(symbol)
        if rows:
            self._intraday_cache[symbol] = rows
            self._intraday_at[symbol] = now
        return rows

    def intraday_series(self, symbol, interval="15m", days=5):
        """Intraday bars for the last `days` sessions at `interval`
        (1m/5m/15m/30m/60m): real fetch when available, else a deterministic
        simulated walk between daily closes (offline/testing)."""
        symbol = symbol.upper()
        if interval not in ("1m", "5m", "15m", "30m", "60m"):
            interval = "15m"
        try:
            days = max(1, min(30, int(days)))
        except (TypeError, ValueError):
            days = 5
        if symbol in self._real_symbols:
            from backend.realdata import fetch_intraday_range

            fetcher = self._intraday_fetcher or fetch_intraday_range
            try:
                try:
                    data = fetcher({symbol: UNIVERSE[symbol][2]},
                                   interval=interval, days=days) or {}
                except TypeError:
                    data = fetcher({symbol: UNIVERSE[symbol][2]}) or {}
            except Exception:
                data = {}
            rows = data.get(symbol)
            if rows:
                return rows
        dated = self.dated_closes(symbol) or []
        if not dated:
            return []
        steps_map = {"1m": 375, "5m": 78, "15m": 26, "30m": 13, "60m": 7}
        mins_map = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "60m": 60}
        steps, step_min = steps_map[interval], mins_map[interval]
        vol = UNIVERSE[symbol][4]
        rows = []
        window = dated[-days:]
        prev_close = window[0][1]
        for date_str, close in window:
            rng = random.Random(_seed(symbol + date_str))
            prev_px = prev_close
            for i in range(1, steps + 1):
                frac = i / steps
                px = prev_close + (close - prev_close) * frac
                if i < steps:
                    px *= math.exp(rng.gauss(0, vol * 0.15))
                mins = 9 * 60 + 30 + i * step_min
                rows.append({
                    "date": f"{date_str}T{mins // 60:02d}:{mins % 60:02d}",
                    "open": round(float(prev_px), 4),
                    "high": round(float(max(px, prev_px)), 4),
                    "low": round(float(min(px, prev_px)), 4),
                    "close": round(float(px), 4), "volume": 0,
                })
                prev_px = px
            prev_close = close
        return rows

    def history(self, symbol, range_name="1M"):
        """Series of {date, close} for a range: 1D, 1W, 1M, 6M, 1Y, 5Y."""
        symbol = symbol.upper()
        if symbol not in UNIVERSE:
            return None
        range_name = (range_name or "1M").upper()
        if range_name not in RANGES:
            range_name = "1M"
        quote = self.get(symbol)
        if range_name == "1D":
            bars = self.intraday_bars(symbol)
            if bars:
                return [{"date": b["date"][11:16], "close": round(float(b["close"]), 2)}
                        for b in bars]
            rng = random.Random(_seed(symbol) ^ int(quote["updated_at"][:10].replace("-", "")))
            points, price = [], quote["open"]
            steps = 78  # 5-minute bars, 6.5h session
            for i in range(steps):
                frac = (i + 1) / steps
                price = quote["open"] + (quote["price"] - quote["open"]) * frac
                price *= math.exp(rng.gauss(0, 0.0008))
                points.append({
                    "date": (datetime.now().replace(hour=9, minute=30)
                             + timedelta(minutes=5 * i)).strftime("%H:%M"),
                    "close": round(price, 2),
                })
            points[-1]["close"] = quote["price"]
            return points
        days = RANGES[range_name]
        closes = self.closes(symbol)[-days:]
        dates = self._dates.get(symbol)
        if dates:  # real data: use the actual trading dates
            return [{"date": d, "close": round(c, 2)}
                    for d, c in zip(dates[-days:], closes)]
        today = datetime.now().date()
        return [
            {"date": (today - timedelta(days=days - 1 - i)).isoformat(),
             "close": round(c, 2)}
            for i, c in enumerate(closes)
        ]

    def ohlc(self, symbol, range_name="1M", agg=None):
        """OHLC bars [{date, open, high, low, close}] for a range.
        Real symbols return their actual daily bars; simulated symbols get
        deterministic bars derived from the closes (open = prior close,
        seeded high/low spread)."""
        symbol = symbol.upper()
        if symbol not in UNIVERSE:
            return None
        range_name = (range_name or "1M").upper()
        if range_name not in RANGES:
            range_name = "1M"
        if range_name == "1D":
            bars = self.intraday_bars(symbol)
            if bars:
                return [{
                    "date": b["date"][11:16],
                    "open": round(float(b["open"]), 2),
                    "high": round(float(b["high"]), 2),
                    "low": round(float(b["low"]), 2),
                    "close": round(float(b["close"]), 2),
                    "volume": int(b.get("volume") or 0),
                } for b in bars]
            points = self.history(symbol, "1D")
            q = self.get(symbol)
            prev = q["open"]
            rng = random.Random(_seed(symbol) ^ 999)
            bars = []
            for p in points:
                o, c = prev, p["close"]
                bars.append({
                    "date": p["date"], "open": round(o, 2),
                    "high": round(max(o, c) * 1.0008, 2),
                    "low": round(min(o, c) * 0.9992, 2), "close": c,
                    "volume": int(q["volume"] / 78 * (0.7 + rng.random() * 0.6)),
                })
                prev = c
            return _aggregate_bars(bars, agg)
        days = RANGES[range_name]
        with self._lock:
            stored = list(self._ohlc[symbol]) if self._ohlc.get(symbol) else None
        if stored:
            return _aggregate_bars([dict(r) for r in stored[-days:]], agg)
        dated = self.dated_closes(symbol)
        closes = [c for _, c in dated]
        vol = UNIVERSE[symbol][4] * 0.7
        bars = []
        for i in range(max(0, len(closes) - days), len(closes)):
            o = closes[i - 1] if i > 0 else round(closes[i] * 0.999, 2)
            c = closes[i]
            rng = random.Random(_seed(symbol) ^ i)
            bars.append({
                "date": dated[i][0], "open": round(o, 2),
                "high": round(max(o, c) * (1 + rng.random() * vol), 2),
                "low": round(min(o, c) * (1 - rng.random() * vol), 2),
                "close": round(c, 2),
                "volume": rng.randint(500_000, 20_000_000),
            })
        return _aggregate_bars(bars, agg)

