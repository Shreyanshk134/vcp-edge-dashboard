import io
import csv
from database import db_cursor

# Curated high-liquidity NSE universe (~130 leaders across sectors for fast out-of-the-box sync)
# Users can also click "Sync Full NSE List (2000+)" or add any custom NSE symbol anytime.
STARTER_UNIVERSE = [
    # Aerospace & Defense
    ("HAL", "Hindustan Aeronautics Ltd", "Aerospace & Defense", "Defense Aircraft"),
    ("BEL", "Bharat Electronics Ltd", "Aerospace & Defense", "Defense Electronics"),
    ("MAZDOCK", "Mazagon Dock Shipbuilders Ltd", "Aerospace & Defense", "Shipbuilding"),
    ("BDL", "Bharat Dynamics Ltd", "Aerospace & Defense", "Missiles & Munitions"),
    ("COCHINSHIP", "Cochin Shipyard Ltd", "Aerospace & Defense", "Shipbuilding"),
    ("GRSE", "Garden Reach Shipbuilders", "Aerospace & Defense", "Shipbuilding"),
    ("DATAPATTNS", "Data Patterns (India) Ltd", "Aerospace & Defense", "Defense Electronics"),
    ("PARAS", "Paras Defence and Space Tech", "Aerospace & Defense", "Defense Optics"),
    ("SOLARINDS", "Solar Industries India Ltd", "Aerospace & Defense", "Explosives & Defense"),
    ("MTARTECH", "MTAR Technologies Ltd", "Aerospace & Defense", "Precision Engineering"),

    # Pharmaceuticals & Healthcare
    ("SUNPHARMA", "Sun Pharmaceutical Industries", "Pharmaceuticals & Healthcare", "Formulations"),
    ("DIVISLAB", "Divi's Laboratories Ltd", "Pharmaceuticals & Healthcare", "API & CDMO"),
    ("CIPLA", "Cipla Ltd", "Pharmaceuticals & Healthcare", "Formulations"),
    ("DRREDDY", "Dr. Reddy's Laboratories Ltd", "Pharmaceuticals & Healthcare", "Formulations"),
    ("LUPIN", "Lupin Ltd", "Pharmaceuticals & Healthcare", "Formulations"),
    ("AUROPHARMA", "Aurobindo Pharma Ltd", "Pharmaceuticals & Healthcare", "Formulations"),
    ("TORNTPHARM", "Torrent Pharmaceuticals Ltd", "Pharmaceuticals & Healthcare", "Formulations"),
    ("LAURUSLABS", "Laurus Labs Ltd", "Pharmaceuticals & Healthcare", "API & CDMO"),
    ("NATCOPHARM", "Natco Pharma Ltd", "Pharmaceuticals & Healthcare", "Specialty Pharma"),
    ("APOLLOHOSP", "Apollo Hospitals Enterprise", "Pharmaceuticals & Healthcare", "Hospitals"),
    ("MAXHEALTH", "Max Healthcare Institute Ltd", "Pharmaceuticals & Healthcare", "Hospitals"),
    ("FORTIS", "Fortis Healthcare Ltd", "Pharmaceuticals & Healthcare", "Hospitals"),
    ("NEULANDLAB", "Neuland Laboratories Ltd", "Pharmaceuticals & Healthcare", "API & CDMO"),

    # Capital Markets & Financials
    ("BSE", "BSE Ltd", "Capital Markets", "Exchanges"),
    ("CDSL", "Central Depository Services", "Capital Markets", "Depositories"),
    ("MCX", "Multi Commodity Exchange", "Capital Markets", "Exchanges"),
    ("ANGELONE", "Angel One Ltd", "Capital Markets", "Broking"),
    ("MOTILALOFS", "Motilal Oswal Financial", "Capital Markets", "Broking & Wealth"),
    ("HDFCAMC", "HDFC Asset Management Co", "Capital Markets", "Asset Management"),
    ("NAM-INDIA", "Nippon Life India AMC", "Capital Markets", "Asset Management"),
    ("CAMS", "Computer Age Management", "Capital Markets", "RTA & Fintech"),
    ("KFINTECH", "KFin Technologies Ltd", "Capital Markets", "RTA & Fintech"),
    ("BAJFINANCE", "Bajaj Finance Ltd", "Financial Services", "NBFC"),
    ("BAJAJFINSV", "Bajaj Finserv Ltd", "Financial Services", "Insurance & NBFC"),
    ("CHOLAFIN", "Cholamandalam Investment", "Financial Services", "NBFC"),
    ("SHRIRAMFIN", "Shriram Finance Ltd", "Financial Services", "NBFC"),
    ("JIOFIN", "Jio Financial Services Ltd", "Financial Services", "Financial Services"),
    ("PFC", "Power Finance Corporation", "Financial Services", "Power NBFC"),
    ("RECLTD", "REC Ltd", "Financial Services", "Power NBFC"),
    ("LICI", "Life Insurance Corp of India", "Financial Services", "Life Insurance"),

    # Banks
    ("HDFCBANK", "HDFC Bank Ltd", "Banks", "Private Sector Bank"),
    ("ICICIBANK", "ICICI Bank Ltd", "Banks", "Private Sector Bank"),
    ("SBIN", "State Bank of India", "Banks", "Public Sector Bank"),
    ("AXISBANK", "Axis Bank Ltd", "Banks", "Private Sector Bank"),
    ("KOTAKBANK", "Kotak Mahindra Bank Ltd", "Banks", "Private Sector Bank"),
    ("BANKBARODA", "Bank of Baroda", "Banks", "Public Sector Bank"),
    ("PNB", "Punjab National Bank", "Banks", "Public Sector Bank"),
    ("CANBK", "Canara Bank", "Banks", "Public Sector Bank"),
    ("FEDERALBNK", "The Federal Bank Ltd", "Banks", "Private Sector Bank"),
    ("INDUSINDBK", "IndusInd Bank Ltd", "Banks", "Private Sector Bank"),

    # Auto & Auto Components
    ("M&M", "Mahindra & Mahindra Ltd", "Auto & Components", "OEM"),
    ("TATAMOTORS", "Tata Motors Ltd", "Auto & Components", "OEM"),
    ("MARUTI", "Maruti Suzuki India Ltd", "Auto & Components", "OEM"),
    ("BAJAJ-AUTO", "Bajaj Auto Ltd", "Auto & Components", "Two-Wheelers"),
    ("TVSMOTOR", "TVS Motor Company Ltd", "Auto & Components", "Two-Wheelers"),
    ("EICHERMOT", "Eicher Motors Ltd", "Auto & Components", "Two-Wheelers"),
    ("HEROMOTOCO", "Hero MotoCorp Ltd", "Auto & Components", "Two-Wheelers"),
    ("BHARATFORG", "Bharat Forge Ltd", "Auto & Components", "Forgings"),
    ("MOTHERSON", "Samvardhana Motherson Intl", "Auto & Components", "Wiring & Parts"),
    ("UNOMINDA", "UNO Minda Ltd", "Auto & Components", "Auto Electronics"),
    ("SONACOMS", "Sona BLW Precision Forgings", "Auto & Components", "EV Components"),
    ("SANSERA", "Sansera Engineering Ltd", "Auto & Components", "Precision Parts"),

    # IT & Digital Tech
    ("TCS", "Tata Consultancy Services", "IT & Digital", "IT Services"),
    ("INFY", "Infosys Ltd", "IT & Digital", "IT Services"),
    ("HCLTECH", "HCL Technologies Ltd", "IT & Digital", "IT Services"),
    ("WIPRO", "Wipro Ltd", "IT & Digital", "IT Services"),
    ("TECHM", "Tech Mahindra Ltd", "IT & Digital", "IT Services"),
    ("PERSISTENT", "Persistent Systems Ltd", "IT & Digital", "Midcap IT"),
    ("COFORGE", "Coforge Ltd", "IT & Digital", "Midcap IT"),
    ("KPITTECH", "KPIT Technologies Ltd", "IT & Digital", "Auto ER&D"),
    ("TATAELXSI", "Tata Elxsi Ltd", "IT & Digital", "ER&D"),
    ("NETWEB", "Netweb Technologies India", "IT & Digital", "AI & Servers"),
    ("DIXON", "Dixon Technologies (India)", "Capital Goods & EMS", "Electronics Mfg"),
    ("KAYNES", "Kaynes Technology India", "Capital Goods & EMS", "Electronics Mfg"),
    ("AMBER", "Amber Enterprises India", "Capital Goods & EMS", "Electronics Mfg"),
    ("PGEL", "PG Electroplast Ltd", "Capital Goods & EMS", "Electronics Mfg"),

    # Capital Goods, Power & Railways
    ("LT", "Larsen & Toubro Ltd", "Capital Goods & EMS", "EPC & Infra"),
    ("SIEMENS", "Siemens Ltd", "Capital Goods & EMS", "Electrical Equip"),
    ("ABB", "ABB India Ltd", "Capital Goods & EMS", "Electrical Equip"),
    ("CGPOWER", "CG Power and Industrial Sol", "Capital Goods & EMS", "Electrical Equip"),
    ("CUMMINSIND", "Cummins India Ltd", "Capital Goods & EMS", "Engines & Power"),
    ("TRITURBINE", "Triveni Turbine Ltd", "Capital Goods & EMS", "Turbines"),
    ("BHEL", "Bharat Heavy Electricals", "Capital Goods & EMS", "Heavy Electricals"),
    ("THERMAX", "Thermax Ltd", "Capital Goods & EMS", "Energy Solutions"),
    ("RVNL", "Rail Vikas Nigam Ltd", "Capital Goods & EMS", "Railways"),
    ("IRFC", "Indian Railway Finance Corp", "Capital Goods & EMS", "Railways"),
    ("TITAGARH", "Titagarh Rail Systems Ltd", "Capital Goods & EMS", "Railways"),
    ("APARINDS", "Apar Industries Ltd", "Capital Goods & EMS", "Cables & Conductors"),
    ("POLYCAB", "Polycab India Ltd", "Capital Goods & EMS", "Cables & Wires"),
    ("KEI", "KEI Industries Ltd", "Capital Goods & EMS", "Cables & Wires"),
    ("SUZLON", "Suzlon Energy Ltd", "Energy & Power", "Renewables"),
    ("INOXWIND", "Inox Wind Ltd", "Energy & Power", "Renewables"),
    ("NTPC", "NTPC Ltd", "Energy & Power", "Power Generation"),
    ("TATAPOWER", "Tata Power Company Ltd", "Energy & Power", "Power Utilities"),
    ("POWERGRID", "Power Grid Corp of India", "Energy & Power", "Transmission"),
    ("ADANIPOWER", "Adani Power Ltd", "Energy & Power", "Power Generation"),
    ("RELIANCE", "Reliance Industries Ltd", "Energy & Power", "Oil, Retail & Telecom"),
    ("ONGC", "Oil & Natural Gas Corp", "Energy & Power", "Oil & Gas"),

    # Metals & Materials
    ("TATASTEEL", "Tata Steel Ltd", "Metals & Mining", "Steel"),
    ("JSWSTEEL", "JSW Steel Ltd", "Metals & Mining", "Steel"),
    ("HINDALCO", "Hindalco Industries Ltd", "Metals & Mining", "Aluminium & Copper"),
    ("VEDL", "Vedanta Ltd", "Metals & Mining", "Diversified Metals"),
    ("NATIONALUM", "National Aluminium Co Ltd", "Metals & Mining", "Aluminium"),
    ("HINDCOPPER", "Hindustan Copper Ltd", "Metals & Mining", "Copper"),
    ("JINDALSTEL", "Jindal Steel & Power Ltd", "Metals & Mining", "Steel"),
    ("COALINDIA", "Coal India Ltd", "Metals & Mining", "Mining"),

    # Chemicals
    ("SRF", "SRF Ltd", "Chemicals", "Specialty Chemicals"),
    ("PIIND", "PI Industries Ltd", "Chemicals", "Agrochemicals"),
    ("DEEPAKNTR", "Deepak Nitrite Ltd", "Chemicals", "Specialty Chemicals"),
    ("NAVINFLUOR", "Navin Fluorine Intl Ltd", "Chemicals", "Fluorochemicals"),
    ("CLEAN", "Clean Science and Technology", "Chemicals", "Specialty Chemicals"),
    ("TATACHEM", "Tata Chemicals Ltd", "Chemicals", "Basic Chemicals"),
    ("AARTIIND", "Aarti Industries Ltd", "Chemicals", "Specialty Chemicals"),

    # Consumer, Retail, Telecom & Realty
    ("TRENT", "Trent Ltd", "Consumer & Retail", "Apparel Retail"),
    ("TITAN", "Titan Company Ltd", "Consumer & Retail", "Jewellery & Watches"),
    ("KALYANKJIL", "Kalyan Jewellers India Ltd", "Consumer & Retail", "Jewellery"),
    ("DMART", "Avenue Supermarts Ltd", "Consumer & Retail", "Supermarkets"),
    ("VBL", "Varun Beverages Ltd", "Consumer & Retail", "Beverages"),
    ("ITC", "ITC Ltd", "Consumer & Retail", "FMCG"),
    ("HINDUNILVR", "Hindustan Unilever Ltd", "Consumer & Retail", "FMCG"),
    ("NESTLEIND", "Nestle India Ltd", "Consumer & Retail", "FMCG"),
    ("ZOMATO", "Eternal (Zomato) Ltd", "Consumer & Retail", "Consumer Tech"),
    ("INDIGO", "InterGlobe Aviation Ltd", "Consumer & Retail", "Aviation"),
    ("INDHOTEL", "The Indian Hotels Co Ltd", "Consumer & Retail", "Hospitality"),
    ("BHARTIARTL", "Bharti Airtel Ltd", "Telecom", "Telecom Services"),
    ("DLF", "DLF Ltd", "Realty", "Real Estate"),
    ("GODREJPROP", "Godrej Properties Ltd", "Realty", "Real Estate"),
    ("OBEROIRLTY", "Oberoi Realty Ltd", "Realty", "Real Estate"),
    ("PRESTIGE", "Prestige Estates Projects", "Realty", "Real Estate"),
    ("PHOENIXLTD", "The Phoenix Mills Ltd", "Realty", "Retail Malls"),
    ("LODHA", "Macrotech Developers Ltd", "Realty", "Real Estate"),
]


def seed_starter_universe():
    with db_cursor() as cur:
        for sym, name, sector, industry in STARTER_UNIVERSE:
            cur.execute(
                """
                INSERT OR IGNORE INTO stocks (symbol, name, sector, industry, segment, price_band)
                VALUES (?, ?, ?, ?, 'Mainboard', 20.0)
                """,
                (sym, name, sector, industry),
            )
        # Seed sample IPOs / Lock-ins / ESM if completely empty so UI isn't blank
        if cur.execute("SELECT COUNT(*) FROM ipos").fetchone()[0] == 0:
            sample_ipos = [
                ("Sample Mainboard Tech IPO", "SAMPTECH", "Mainboard", "Open", "2026-12-10", "2026-12-15", "₹400 – ₹422", 650.0, 8.4, "2026-08-14", "Sample entry — edit or import your own IPO tracker CSV"),
                ("Sample Precision Mfg SME", "SAMPMFG", "SME", "Open", "2026-12-11", "2026-12-16", "₹170 – ₹179", 48.0, 14.2, "2026-09-20", "Sample SME entry"),
                ("Sample Clean Energy Ltd", "SAMPCLEAN", "Mainboard", "DRHP Filed", "", "", "TBA", 1200.0, 0.0, "2026-11-28", "DRHP filed with SEBI"),
            ]
            cur.executemany(
                """INSERT INTO ipos (company, symbol, board, status, open_date, close_date, price_band, issue_size_cr, subscription_x, drhp_date, notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                sample_ipos,
            )

        if cur.execute("SELECT COUNT(*) FROM lockins").fetchone()[0] == 0:
            sample_lockins = [
                ("Netweb Technologies India", "NETWEB", "Mainboard", "2026-12-22", "Pre-IPO - 1 Year", 0, 1850000, 3.3, 410.5, 4.2, 185.0),
                ("Kaynes Technology India", "KAYNES", "Mainboard", "2027-01-05", "Anchor - 90 days", 0, 620000, 1.0, 295.0, 2.8, 120.4),
                ("Sample SME Listing Ltd", "SAMPSME", "SME", "2026-12-18", "Anchor - 30 days", 0, 450000, 4.8, 18.2, 6.5, 22.0),
            ]
            cur.executemany(
                """INSERT INTO lockins (company, symbol, board, unlock_date, lockin_type, is_promoter, shares_unlocked, pct_company, value_cr, days_of_volume, vs_issue_pct)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                sample_lockins,
            )

        if cur.execute("SELECT COUNT(*) FROM esm_stocks").fetchone()[0] == 0:
            sample_esm = [
                ("SAMPLEESM1", "Sample Microcap Infra Ltd", "NSE", "Stage I", "Exit candidate", "2026-09-12", "2026-12-19", "90-day surveillance window completing"),
                ("SAMPLEESM2", "Sample Textiles SME Ltd", "BSE", "Stage II", "Stage II → I", "2026-10-01", "2026-12-28", "Volatility moderating"),
            ]
            cur.executemany(
                """INSERT OR IGNORE INTO esm_stocks (symbol, company, exchange, esm_stage, radar_call, entry_date, expected_review_date, notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                sample_esm,
            )


def sync_nse_equity_list(max_stocks: int = 500) -> dict:
    """
    Fetches NSE official EQUITY_L.csv and merges symbols into local stocks table.
    """
    url = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/csv,text/plain,*/*",
    }
    import requests
    resp = requests.get(url, headers=headers, timeout=15)
    resp.raise_for_status()
    reader = csv.DictReader(io.StringIO(resp.text))
    added = 0
    with db_cursor() as cur:
        for row in reader:
            sym = (row.get("SYMBOL") or "").strip()
            name = (row.get("NAME OF COMPANY") or sym).strip()
            series = (row.get(" SERIES") or row.get("SERIES") or "").strip()
            listing_date = (row.get(" DATE OF LISTING") or row.get("DATE OF LISTING") or "").strip()
            if not sym or series != "EQ":
                continue
            cur.execute(
                """
                INSERT INTO stocks (symbol, name, sector, industry, segment, listing_date)
                VALUES (?, ?, 'NSE Equity', 'General', 'Mainboard', ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    name=excluded.name,
                    listing_date=COALESCE(NULLIF(excluded.listing_date, ''), stocks.listing_date)
                """,
                (sym, name, listing_date),
            )
            added += 1
            if max_stocks and added >= max_stocks:
                break
    return {"synced": added}
