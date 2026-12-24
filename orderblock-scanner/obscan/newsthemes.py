"""The themes the Events tab looks for in a headline, and the F&O stocks each one touches, with the reason.

Each theme is something a group of listed companies depends on: crude oil, the rupee, interest rates, the monsoon,
metal prices, defence orders... ``find`` is the wording that names it in a headline. ``when_up`` says which way an
exposed group usually goes when the theme rises (+1 gains, -1 loses, 0 affected either way). These are the
textbook links an analyst would draw, written down with their reasons; the app has not measured them, and the
Events tab says so on every row. ``up`` and ``down`` are wording that says, anywhere in the headline, which way the
theme moved ("RBI cuts repo rate"); otherwise ``newsimpact`` reads the common words next to the theme ("crude
falls"). ``unless`` drops the theme when the headline is about something else that uses the same words.

Display only: nothing here changes an alert, tier, grade, plan, cost or the forward test (``tests/test_news.py``
checks that no engine module imports it). Every symbol is an F&O stock or an index (``tests/test_newsimpact.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Exposure:
    label: str                 # "Fuel retailers"
    symbols: tuple[str, ...]   # F&O stocks, largest first, or index symbols for the whole market
    when_up: int               # +1: usually gains when the theme rises; -1: usually loses; 0: either way
    why: str                   # the reason, in plain words


@dataclass(frozen=True)
class Theme:
    key: str
    label: str                 # "Crude oil"
    rises: str                 # what "up" means, for "hurt when crude rises"
    find: re.Pattern[str]
    exposures: tuple[Exposure, ...]
    up: re.Pattern[str] | None = None
    down: re.Pattern[str] | None = None
    unless: re.Pattern[str] | None = None
    company: bool = False      # news about one company: a named stock takes the direction, its group does not
    price: bool = False        # a price: "crude imports fall" says nothing about which way crude's price went


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


def _x(label: str, symbols: str, when_up: int, why: str) -> Exposure:
    return Exposure(label, tuple(symbols.split()), when_up, why)


# Groups used by several themes, largest companies first (the screen shows the first few).
FUEL_RETAIL = "BPCL IOC HINDPETRO"
OIL_PRODUCERS = "ONGC OIL"
IT_SERVICES = "TCS INFY HCLTECH WIPRO TECHM LTM PERSISTENT COFORGE MPHASIS"
PHARMA_EXPORT = "SUNPHARMA DRREDDY CIPLA LUPIN AUROPHARMA ZYDUSLIFE DIVISLAB GLENMARK"
BANKS = "HDFCBANK ICICIBANK SBIN AXISBANK KOTAKBANK BANKBARODA PNB CANBK"
LENDERS = "BAJFINANCE SHRIRAMFIN CHOLAFIN LICHSGFIN PNBHOUSING"
REALTY = "DLF LODHA GODREJPROP PRESTIGE OBEROIRLTY PHOENIXLTD"
AUTOS = "MARUTI M&M TMPV BAJAJ-AUTO EICHERMOT TVSMOTOR HEROMOTOCO HYUNDAI ASHOKLEY"
RURAL_VEHICLES = "M&M HEROMOTOCO TVSMOTOR BAJAJ-AUTO"
STEEL = "TATASTEEL JSWSTEEL JINDALSTEL SAIL"
METALS = "TATASTEEL JSWSTEEL HINDALCO VEDL JINDALSTEL SAIL NMDC NATIONALUM HINDZINC"
FMCG = "HINDUNILVR ITC NESTLEIND BRITANNIA DABUR MARICO GODREJCP COLPAL TATACONSUM"
FARM_INPUTS = "COROMANDEL UPL PIIND"
POWER_MAKERS = "NTPC TATAPOWER ADANIPOWER JSWENERGY NHPC"
CLEAN_ENERGY = "ADANIGREEN SUZLON WAAREEENER PREMIERENE INOXWIND TATAPOWER NTPC JSWENERGY"
CAPEX = "LT BHEL SIEMENS ABB CGPOWER CUMMINSIND POWERINDIA ENRIN RVNL NBCC"
CEMENT = "ULTRACEMCO GRASIM SHREECEM AMBUJACEM"
DEFENCE = "HAL BEL BDL MAZDOCK COCHINSHIP SOLARINDS DATAPATTNS"
TELECOM = "BHARTIARTL IDEA INDUSTOWER"
MARKET = "NIFTY BANKNIFTY"
EXCHANGES = "BSE ANGELONE CDSL MCX MOTILALOFS"
AUTO_PARTS_EXPORT = "MOTHERSON BHARATFORG SONACOMS"
INSURERS = "SBILIFE HDFCLIFE ICICILIFE ICICIGI LICI POLICYBZR"

# Words that say a rate went up or down; and that it stayed put.
RATE_UP = r"\b(?:hikes?|hiked|raises?|raised|hawkish|tighten\w*)\b"
RATE_DOWN = r"\b(?:cuts?|cutting|lowers?|lowered|slash\w*|dovish|eas(?:e|es|ed|ing))\b"
CENTRAL_BANKS_ABROAD = (r"(?-i:\bFed\b)|\b(?:FOMC|Federal Reserve|ECB|BoE|BoJ|PBoC|Bank of England|Bank of Japan"
                        r"|European Central Bank|People's Bank of China)\b")

THEMES: tuple[Theme, ...] = (
    Theme("crude", "Crude oil", "crude rises",
          _rx(r"\b(?:crude|brent|wti|oil prices?|oil rates?|opec\+?|oil (?:rallies|jumps|surges|soars|climbs|rises"
              r"|gains|falls|slips|slumps|drops|tumbles|plunges|eases|extends))\b"),
          (_x("Fuel retailers", FUEL_RETAIL, -1, "Crude is their main cost: when it rises faster than pump prices, "
              "their margins shrink."),
           _x("Oil producers", OIL_PRODUCERS, 1, "They sell crude: a higher price lifts their earnings, unless the "
              "government adds a windfall tax."),
           _x("Paints and adhesives", "ASIANPAINT PIDILITIND", -1, "Many of their raw materials are made from "
              "crude."),
           _x("Airline", "INDIGO", -1, "Jet fuel, made from crude, is one of an airline's biggest costs."),
           _x("Refiner", "RELIANCE", 0, "Refining margins, not the crude price alone, decide the effect.")),
          unless=_rx(r"\b(?:edible|palm|cooking|soybean|sunflower|mustard) oil\b"), price=True),
    Theme("gas", "Natural gas and LNG", "gas prices rise",
          _rx(r"\b(?:natural gas|lng|gas prices?|apm gas|cng prices?|png prices?|henry hub)\b"),
          (_x("Gas producers", OIL_PRODUCERS, 1, "They sell the gas they produce."),
           _x("Gas transport and import", "GAIL PETRONET", 0, "They carry and import gas: volumes matter more than "
              "the price.")), price=True),
    Theme("rupee", "The rupee", "the rupee strengthens",
          _rx(r"\b(?:rupee|usd/inr|usdinr)\b"),
          (_x("IT services", IT_SERVICES, -1, "They earn in dollars and pay most costs in rupees: a weaker rupee "
              "lifts their profit."),
           _x("Pharma exporters", PHARMA_EXPORT, -1, "Much of their sales is in US dollars."),
           _x("Fuel retailers", FUEL_RETAIL, 1, "They pay for crude in dollars: a weaker rupee raises their costs."),
           _x("Airline", "INDIGO", 1, "Fuel and aircraft leases are paid in dollars.")),
          up=_rx(r"\b(?:strengthens?|strengthened|appreciates?|appreciated|recovers?|recovered)\b"),
          down=_rx(r"\b(?:weakens?|weakened|depreciates?|depreciated)\b")),
    Theme("india_rates", "RBI and interest rates", "rates go up",
          _rx(r"\b(?:repo(?: rate)?|monetary policy|mpc|rbi policy|policy rates?|interest rates?|rate cuts?"
              r"|rate hikes?|crr|dovish|hawkish)\b|\brbi\b[^.]{0,30}\brates\b"),
          (_x("NBFCs and housing lenders", LENDERS, -1, "They borrow to lend: lower rates cut their funding "
              "costs."),
           _x("Real estate", REALTY, -1, "Cheaper home loans help sales."),
           _x("Autos", "MARUTI M&M BAJAJ-AUTO TVSMOTOR HEROMOTOCO", -1, "Most vehicles are bought on loans."),
           _x("Banks", BANKS, 0, "Mixed: lower rates cut what banks earn on loans before their deposit costs fall, "
              "but they help loan growth.")),
          up=_rx(RATE_UP), down=_rx(RATE_DOWN), unless=_rx(CENTRAL_BANKS_ABROAD)),
    Theme("us_rates", "The US Fed and bond yields", "US rates rise",
          _rx(r"(?-i:\bFed\b)|\b(?:fomc|federal reserve|powell|treasury yields?|us yields?|bond yields?)\b"),
          (_x("Whole market", MARKET, -1, "Foreign investors tend to take money out of markets like India when US "
              "rates rise, and bring it back when they fall."),
           _x("IT services", IT_SERVICES, 0, "US rates steer US clients' tech budgets and the dollar: the effect is "
              "mixed.")),
          up=_rx(RATE_UP), down=_rx(RATE_DOWN)),
    Theme("fpi", "Foreign investors", "foreign investors buy",
          _rx(r"\b(?:fpis?|fiis?|foreign (?:portfolio )?investors?|foreign funds?|foreign (?:in|out)flows?)\b"),
          (_x("Whole market", MARKET, 1, "Foreign funds own a large part of India's biggest companies: their "
              "buying lifts the market and their selling weighs on it."),),
          up=_rx(r"\b(?:buy\w*|bought|pump\w*|inflows?|net buyers?|return\w*)\b"),
          down=_rx(r"\b(?:sell\w*|sold|outflows?|pull\w* out|withdraw\w*|dump\w*|net sellers?|exodus)\b")),
    Theme("inflation", "Inflation", "inflation rises",
          _rx(r"\b(?:inflation|cpi|wpi|food prices?|vegetable prices?|onion prices?|tomato prices?)\b"),
          (_x("Rate-sensitive stocks", "BAJFINANCE SHRIRAMFIN DLF LODHA GODREJPROP", -1, "Higher inflation makes "
              "rate cuts less likely, which keeps loans dear."),
           _x("FMCG", FMCG, -1, "Dearer inputs squeeze their margins until they raise prices.")),
          unless=_rx(r"\b(?:us|u\.s\.|american|japan|japanese|uk|british|euro ?zone|european|china|chinese|german"
                     r"|global)(?:['\u2019]s)? (?:wholesale |retail |consumer |core )?(?:inflation|cpi)\b")),
    Theme("growth", "Growth data", "the economy speeds up",
          _rx(r"\b(?:gdp (?:growth|data|numbers?|forecast|estimate|print)|(?:india'?s|indian) (?:gdp|economy"
              r"|economic growth)|iip|industrial output|core sector|pmi|growth (?:forecast|estimate|rate))\b"),
          (_x("Whole market", MARKET, 1, "Faster growth supports company earnings across the market."),)),
    Theme("capex", "Government spending", "spending rises",
          _rx(r"\b(?:union budget|budget 20\d\d|interim budget|government capex|public capex|capex (?:cycle|push)"
              r"|infra(?:structure)? (?:spending|push|outlay)|government spending|public spending)\b"),
          (_x("Capital goods and infra", CAPEX, 1, "Government projects are a large part of their orders."),
           _x("Cement", CEMENT, 1, "Roads, rail lines and housing projects use cement.")),
          up=_rx(r"\b(?:boost\w*|record|push|hike[sd]?|raise[sd]?|jump\w*|higher|allocat\w*)\b"),
          down=_rx(r"\b(?:cuts?|squeez\w*|lower|slash\w*|curb\w*|slows?|slowdown)\b"),
          unless=_rx(r"\bbudget (?:airlines?|carriers?|phones?|hotels?|segment)\b")),
    Theme("rail", "Railways", "rail spending rises",
          _rx(r"\b(?:railways?|indian railways|vande bharat|kavach|freight corridor|metro rail"
              r"|rail (?:projects?|budget|capex|orders?|network|freight))\b"),
          (_x("Rail companies", "RVNL IRFC CONCOR", 0, "Rail spending, orders and freight volumes are their "
              "business."),)),
    Theme("defence", "Defence", "defence spending or orders rise",
          _rx(r"\b(?:defence|defense|military|missiles?|fighter jets?|warships?|submarines?|drdo|armed forces"
              r"|ammunition|defence acquisition council)\b"),
          (_x("Defence makers", DEFENCE, 1, "Defence budgets, orders and export deals are their business."),)),
    Theme("conflict", "War and tension", "tension rises",
          _rx(r"\bwar (?:in|on|between|with|fears?|risks?|threat)\b|\b(?:ukraine|russia|israel|iran|gaza|middle east"
              r"|pakistan|taiwan|houthis?|red sea|hormuz|west asia)\b[^.]{0,40}\b(?:war|conflict|attacks?|strikes?"
              r"|tensions?|ceasefire|truce)\b|\b(?:war|conflict|attacks?|strikes?|tensions?|ceasefire|truce)\b[^.]{0,40}"
              r"\b(?:ukraine|russia|israel|iran|gaza|middle east|pakistan|taiwan|houthis?|red sea|hormuz|west asia)\b"
              r"|\bgeopolitical (?:tensions?|risks?|worries)\b|\bborder tensions?\b|\bair ?strikes?\b"
              r"|\bmissile attacks?\b|\bmilitary escalation\b"),
          (_x("Defence makers", DEFENCE, 1, "Conflict raises the odds of new defence orders."),
           _x("Fuel retailers and airline", "BPCL IOC HINDPETRO INDIGO", -1, "Conflict near oil-producing regions "
              "tends to push crude up, which raises their costs."),
           _x("Whole market", MARKET, -1, "Markets usually fall when tension rises and recover when it eases.")),
          up=_rx(r"\b(?:war|conflict|airstrikes?|air strikes?|missile|attacks?|escalat\w*|intensif\w*)\b"),
          down=_rx(r"\b(?:ceasefire|truce|peace|de-?escalat\w*|eases?)\b"),
          unless=_rx(r"\b(?:price|talent|tariff|trade|bidding|currency|subscriber|fare|discount|cola|ad) wars?\b"
                     r"|\b(?:cyber|heart|panic)[ -]attacks?\b|\btrade truce\b")),
    Theme("tariffs", "Tariffs and trade deals", "tariffs go up",
          _rx(r"\b(?:tariffs?|trade (?:deals?|pacts?|agreements?|wars?|talks|truce)|ftas?|free trade"
              r"|reciprocal)\b"),
          (_x("Auto-part exporters", AUTO_PARTS_EXPORT, -1, "Tariffs make their goods dearer for buyers abroad; "
              "trade deals that cut them help."),
           _x("Pharma exporters", PHARMA_EXPORT, -1, "The US is their biggest market for generic medicines.")),
          up=_rx(r"\b(?:hikes?|raises?|imposes?|slaps?|new tariffs?|threat\w*|escalat\w*|trade war|steeper"
                 r"|higher)\b"),
          down=_rx(r"\b(?:cuts?|deals?|pacts?|agreements?|truce|ftas?|free trade|exempt\w*|relief|roll(?:s|ed)? back"
                   r"|rollback|pause[sd]?|waive\w*|lower)\b"),
          unless=_rx(r"\b(?:mobile|telecom|prepaid|postpaid|data|jio|airtel|vodafone|power|electricity|feed-in)"
                     r" tariffs?\b|\btariffs? (?:hike|plans?) (?:for|by|of) (?:jio|airtel|vi|vodafone)\b")),
    Theme("telecom", "Telecom tariffs and spectrum", "mobile tariffs go up",
          _rx(r"\b(?:mobile|telecom|prepaid|postpaid|data) (?:tariffs?|plans?|prices?)\b|\b(?:spectrum|arpu"
              r"|agr dues?)\b|\btariff hikes?\b[^.]{0,40}\b(?:jio|airtel|vodafone|telecom|mobile)\b"),
          (_x("Telecom", TELECOM, 1, "Higher tariffs lift what they earn from each user."),),
          up=_rx(r"\b(?:hikes?|raises?|increase\w*|costlier|dearer)\b"),
          down=_rx(r"\b(?:cuts?|cheaper|lower\w*)\b")),
    Theme("us_visa", "US work visas", "US work visas get dearer or scarcer",
          _rx(r"\bh-?1b\b|\bwork visas?\b|\bvisa fees?\b|\bl-1 visas?\b"),
          (_x("IT services", IT_SERVICES, -1, "They send engineers to US clients on these visas: dearer or fewer "
              "visas raise their costs."),),
          up=_rx(r"\b(?:hikes?|curbs?|restrict\w*|tighten\w*|caps?|ban\w*|costlier|crackdown)\b"),
          down=_rx(r"\b(?:relief|eas\w*|exempt\w*|waive\w*|roll(?:s|ed)? back)\b")),
    Theme("tech_spend", "Tech spending and AI", "tech spending rises",
          _rx(r"\b(?:it services|it spending|tech spending|it deal wins?|large deals?|discretionary spending"
              r"|it outsourcing|accenture)\b"),
          (_x("IT services", IT_SERVICES, 0, "Client budgets, large deals and AI decide their growth; Accenture's "
              "results are read across to them."),)),
    Theme("steel", "Steel prices", "steel prices rise",
          _rx(r"\bsteel (?:prices?|rates?|demand|imports?|exports?|output)\b|\b(?:safeguard|anti-?dumping) duty\b"
              r"[^.]{0,40}\bsteel\b|\bsteel\b[^.]{0,40}\b(?:safeguard|anti-?dumping) duty\b"),
          (_x("Steel makers", STEEL, 1, "They sell steel: its price drives their profit."),
           _x("Steel pipes", "APLAPOLLO", -1, "Steel is its main raw material.")),
          up=_rx(r"\b(?:safeguard|anti-?dumping) duty\b|\bhikes?\b"), price=True),
    Theme("aluminium", "Aluminium", "aluminium rises", _rx(r"\balumin(?:i)?um\b"),
          (_x("Aluminium makers", "HINDALCO NATIONALUM VEDL", 1, "They sell aluminium: its price drives their "
              "profit."),), price=True),
    Theme("zinc", "Zinc and silver", "zinc and silver rise", _rx(r"\b(?:zinc|silver)\b"),
          (_x("Zinc and silver miners", "HINDZINC VEDL", 1, "Zinc and silver are what they mine and sell."),),
          unless=_rx(r"\bsilver (?:jubilee|lining)\b|\b(?:today in|check (?:24k|22k|latest)|latest rates)\b"),
          price=True),
    Theme("copper", "Copper", "copper rises", _rx(r"\bcopper\b"),
          (_x("Copper smelter", "HINDALCO", 1, "Hindalco also smelts and sells copper."),
           _x("Cable makers", "POLYCAB KEI APARINDS", -1, "Copper is their main raw material.")), price=True),
    Theme("china", "China's economy", "China's economy speeds up",
          _rx(r"\bchina(?:'s)?\b[^.]{0,50}\b(?:stimulus|steel|property|economy|gdp|growth|slowdown|dumping)\b"
              r"|\b(?:stimulus|dumping)\b[^.]{0,30}\bchina\b"),
          (_x("Metals", METALS, 1, "China uses about half the world's metals: its demand sets metal prices."),),
          up=_rx(r"\b(?:stimulus|rebound\w*|recover\w*|boost\w*|accelerat\w*)\b"),
          down=_rx(r"\b(?:slowdown|slows?|slowing|dumping|deflation|weak\w*|contract\w*)\b")),
    Theme("metals", "Metal prices", "metal prices rise", _rx(r"\b(?:metal prices?|base metals?|lme)\b"),
          (_x("Metals", METALS, 1, "Metal prices drive what they earn."),), price=True),
    Theme("iron_ore", "Iron ore", "iron ore rises", _rx(r"\biron ore\b"),
          (_x("Iron ore miner", "NMDC", 1, "It mines and sells iron ore."),
           _x("Steel makers", STEEL, 0, "Iron ore is their raw material, but its price tends to follow steel's.")),
          price=True),
    Theme("coal", "Coal", "coal demand or prices rise",
          _rx(r"\bcoal (?:prices?|demand|imports?|output|production|supply|shortage|stocks?|auctions?)\b"),
          (_x("Coal miner", "COALINDIA", 1, "It sells coal: more demand and dearer imports favour it."),
           _x("Power producers", POWER_MAKERS, 0, "Coal is their fuel; its cost is mostly passed on to power "
              "buyers."))),
    Theme("power_demand", "Power demand", "power demand rises",
          _rx(r"\b(?:power|electricity|peak) demand\b|\bpower (?:shortage|deficit|consumption|prices?)\b"
              r"|\bheat ?waves?\b|\belectricity (?:consumption|prices?)\b"),
          (_x("Power producers", POWER_MAKERS, 1, "More demand means more units sold, at better prices on the power "
              "exchange."),)),
    Theme("clean_energy", "Clean energy", "support for clean energy grows",
          _rx(r"\b(?:solar|renewables?|renewable energy|green hydrogen|wind (?:energy|power|turbines?)"
              r"|clean energy|green energy|almm)\b"),
          (_x("Clean-energy companies", CLEAN_ENERGY, 0, "Clean-energy policy, auctions and module prices are their "
              "business."),)),
    Theme("monsoon", "Monsoon and farm income", "the monsoon is good",
          _rx(r"\b(?:monsoon|rainfall|kharif|rabi|sowing|rural (?:demand|consumption|economy|wages)|msp"
              r"|crop output|farm income)\b"),
          (_x("FMCG", FMCG, 1, "Much rural income comes from farming: good rains lift spending on soaps, biscuits "
              "and the like."),
           _x("Tractors and two-wheelers", RURAL_VEHICLES, 1, "Farm income drives tractor and motorbike sales."),
           _x("Farm inputs", FARM_INPUTS, 1, "Fertiliser and crop-protection sales follow sowing.")),
          up=_rx(r"\b(?:above[- ]normal|normal|surplus|excess|good|bountiful|early|revival|recover\w*|picks? up"
                 r"|improv\w*|higher)\b"),
          down=_rx(r"\b(?:deficit|deficient|below[- ]normal|weak\w*|delayed|poor|erratic|drought|el ni[nñ]o"
                   r"|slow\w*|lower)\b")),
    Theme("edible_oil", "Edible oils", "edible oils get dearer",
          _rx(r"\b(?:palm oil|edible oils?|cooking oil|soybean oil|sunflower oil)\b"),
          (_x("Food and soap makers", "HINDUNILVR NESTLEIND BRITANNIA MARICO TATACONSUM", -1, "Edible oils are a "
              "big input cost for soaps, biscuits and packaged foods."),), price=True),
    Theme("auto_sales", "Vehicle sales", "sales rise",
          _rx(r"\b(?:auto|vehicle|car|passenger vehicle|pv|two-wheeler|2w|tractor|ev|commercial vehicle|cv)"
              r" (?:sales|dispatches|registrations|volumes|demand)\b|\bvahan\b|\bfada\b|\bsiam\b"),
          (_x("Autos", AUTOS, 1, "Monthly sales are the clearest read on their business."),)),
    Theme("ev", "Electric vehicles", "support for EVs grows",
          _rx(r"\b(?:electric vehicles?|evs?|ev (?:policy|subsid\w*|makers?)|pm e-?drive|battery cells?"
              r"|charging stations?)\b"),
          (_x("EV makers", "TMPV M&M ATHERENERG BAJAJ-AUTO TVSMOTOR", 0, "EV policy and subsidies shape their "
              "newest products."),
           _x("EV parts", "SONACOMS UNOMINDA", 0, "They make motors, controllers and parts for EVs."))),
    Theme("air_traffic", "Air travel", "air traffic rises",
          _rx(r"\b(?:air traffic|passenger traffic|domestic air (?:traffic|travel)|airfares?|flyers|air passengers?"
              r"|airlines?)\b"),
          (_x("Airline and airports", "INDIGO GMRAIRPORT", 1, "More passengers mean more revenue."),)),
    Theme("jet_fuel", "Jet fuel", "jet fuel gets dearer", _rx(r"\b(?:atf|jet fuel|aviation turbine fuel)\b"),
          (_x("Airline", "INDIGO", -1, "Jet fuel is one of an airline's biggest costs."),)),
    Theme("gold", "Gold", "gold rises",
          _rx(r"\bgold (?:prices?|rates?|demand|etfs?)\b|\bgold (?:hits|rises|jumps|surges|falls|slips"
              r"|drops|climbs|gains|eases|soars|tumbles|rallies|extends)\b|\bbullion\b|\bgold(?:,| and) silver\b"),
          (_x("Gold-loan lenders", "MUTHOOTFIN MANAPPURAM", 1, "Gold is the security for their loans: a higher "
              "price lets them lend more against it."),
           _x("Jewellers", "TITAN KALYANKJIL", 0, "A dearer gold price lifts the value of their stock but can slow "
              "buying.")),
          unless=_rx(r"\b(?:today in|check (?:24k|22k|latest)|latest rates|24k|22k|18k)\b"), price=True),
    Theme("fno_rules", "F&O trading rules", "F&O rules get stricter",
          _rx(r"\b(?:f&o|futures and options|derivatives? (?:trading|rules|segment|curbs?)|weekly expir(?:y|ies)"
              r"|lot sizes?|options trading|retail traders?|stt)\b"),
          (_x("Exchanges and brokers", EXCHANGES, -1, "They earn from trading volumes: curbs on F&O trading cut "
              "them."),),
          up=_rx(r"\b(?:curbs?|tighten\w*|restrict\w*|ban\w*|hikes?|raises?|stricter|higher|limits?|crackdown)\b"),
          down=_rx(r"\b(?:eas\w*|relax\w*|roll(?:s|ed)? back|lower\w*|cuts?)\b")),
    Theme("cement", "Cement demand and prices", "cement prices rise",
          _rx(r"\bcement (?:prices?|demand|volumes?|sales|dispatches|rates?|consumption)\b"),
          (_x("Cement makers", CEMENT, 1, "Price and volume are what move a cement maker's profit."),)),
    Theme("housing", "Housing demand", "home sales rise",
          _rx(r"\b(?:housing|home|house|residential|property) (?:sales|prices|demand)\b|\breal estate demand\b"),
          (_x("Real estate", REALTY, 1, "Sales bookings drive their earnings."),)),
    Theme("bank_credit", "Bank loans and deposits", "credit growth rises",
          _rx(r"\b(?:credit growth|loan growth|deposit growth|bad loans?|npas?|gross npa|slippages|bank credit"
              r"|lending rates?|deposit rates?)\b"),
          (_x("Banks", BANKS, 0, "Loans, deposits and bad loans are the core of a bank's profit."),)),
    Theme("insurance", "Insurance", "insurance sales rise",
          _rx(r"\b(?:irdai|insurance (?:premiums?|sales|penetration|rules|bill|amendment)|life insurers?"
              r"|general insurers?|health insurance)\b"),
          (_x("Insurers", INSURERS, 0, "Premium growth and rules on commissions and products decide their "
              "profit."),)),
    Theme("quick_commerce", "Quick commerce and food delivery", "competition heats up",
          _rx(r"\b(?:quick commerce|q-?commerce|food delivery|instant delivery|dark stores?)\b"),
          (_x("Delivery platforms and retail", "ETERNAL SWIGGY DMART", 0, "Fees, competition and losses in quick "
              "commerce move these stocks; supermarkets feel the competition."),)),
    Theme("tobacco", "Cigarette taxes", "taxes on cigarettes rise", _rx(r"\b(?:cigarettes?|tobacco)\b"),
          (_x("Cigarette makers", "ITC GODFRYPHLP", -1, "Higher taxes on cigarettes cut sales or margins."),),
          up=_rx(r"\b(?:hike\w*|raise\w*|increase\w*|cess|higher|duty)\b"),
          down=_rx(r"\b(?:cuts?|lower\w*|relief|unchanged)\b")),
    Theme("liquor", "Liquor", "liquor taxes rise", _rx(r"\b(?:liquor|alcohol|whisky|spirits|excise policy)\b"),
          (_x("Liquor makers", "UNITDSPR RADICO", 0, "State taxes and liquor policy decide their sales."),)),
    Theme("electronics", "Electronics manufacturing", "support for electronics makers grows",
          _rx(r"\b(?:semiconductors?|chip (?:plants?|making|manufacturing|fabs?)|electronics (?:manufacturing"
              r"|pli|exports?|components?)|smartphone (?:exports?|manufacturing|pli))\b"),
          (_x("Electronics makers", "DIXON KAYNES PGEL AMBER SYRMA", 0, "Government incentives and phone exports "
              "drive their orders."),)),
    Theme("hotels", "Travel and hotels", "travel demand rises",
          _rx(r"\b(?:hotels?|tourism|tourists?|travel demand|room rates?)\b"),
          (_x("Hotels", "INDHOTEL", 1, "Travel demand and room rates are its business."),)),
    Theme("ports", "Ports and shipping", "cargo volumes rise",
          _rx(r"\b(?:ports?'? (?:traffic|volumes?|cargo)|container (?:traffic|volumes?)|cargo (?:volumes?|traffic"
              r"|handled)|freight rates?|shipping (?:rates?|routes?|costs?)|red sea)\b"),
          (_x("Ports and logistics", "ADANIPORTS CONCOR", 0, "Cargo volumes decide their revenue."),)),
    Theme("usfda", "US FDA", "the FDA news is good",
          _rx(r"\b(?:usfda|us fda|fda)\b"),
          (_x("Pharma exporters", PHARMA_EXPORT, 1, "FDA approvals open the US market to their medicines; warning "
              "letters and import alerts shut plants out of it."),),
          up=_rx(r"\b(?:approv\w*|nod|clears?|clean chit|eir|vai|nai|zero observations?)\b"),
          down=_rx(r"\b(?:warning letter|import alert|observations?|form 483|oai|rejects?|complete response)\b"),
          company=True),
)
