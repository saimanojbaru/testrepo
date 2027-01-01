"""Plain words for a newcomer: what the app is for, what each screen does, what each term means, and an alert's plan
said as a buy or sell idea in rupees a share. One source for the phone, the desktop and the Telegram bot.

Nothing here changes an alert, its tier, grade, plan or costs, or the forward test: it says the same things in other
words. Every number quoted comes from ``obscan.evidence`` or ``obscan.protocol``, so the guide cannot drift from
what was measured.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from typing import Any

from .evidence import (
    AFTERNOON_SPLIT,
    EDGE_BY_HOUR,
    FITNESS_PLAIN,
    GRADE_A_NET,
    GRADE_EDGE_R,
    GRADE_N,
    PLAN_RR,
    VIX_REALISED_RATIO,
    VOL_POINT_R_MEDIAN,
)
from .insights import AFTERNOON_SEC, CHECK_LABELS, CORE_CHECKS
from .protocol import LOOKS, REGISTERED

# The measurement says no way of trading the alerts is above zero after costs (evidence.FITNESS), so every plain
# plan ends by saying so. Change this only together with evidence.FITNESS, after the forward test decides.
PAPER = "Paper only for now."
SIDES = {"bull": ("Buy", "buy a call (CE)"), "bear": ("Sell", "buy a put (PE)")}
_REG = date.fromisoformat(REGISTERED)
REGISTERED_TEXT = f"{_REG.day} {_REG:%b %Y}"
TESTED_RULES = "timeframes, the strong-zone score, the instrument, the position size and the thin-option spread"


def _rs(value: float) -> str:
    return f"₹{value:,.2f}"


def plain_plan(direction: str | None, entry: float | None, stop: float | None, target: float | None = None,
               waits: bool = False) -> str | None:
    """A plan as a newcomer reads it: buy or sell, where to get in, where to get out if wrong, where to take profit,
    each with what it means a share. ``waits`` when the price is away from the zone and the plan needs it back."""
    if direction not in SIDES or entry is None or stop is None:
        return None
    word, option = SIDES[direction]
    exit_ = f"get out at {_rs(stop)} if wrong (-{_rs(abs(entry - stop))} a share)"
    profit = f", take profit at {_rs(target)} (+{_rs(abs(target - entry))} a share)" if target is not None else ""
    head = (f"{word} idea, only if the price comes back to {_rs(entry)}: " if waits
            else f"{word} idea: get in near {_rs(entry)}, ")
    return (f"{head}{exit_}{profit}. In options: {option} and exit it when the stock reaches these prices. "
            f"{PAPER}")


def with_plain(alert: dict[str, Any]) -> dict[str, Any]:
    """The alert with its plan in plain words, as a copy: the stored alert and the journal keep the original."""
    if "plain" in alert or alert.get("entry") is None or alert.get("stop") is None:
        return alert
    line = plain_plan(alert.get("direction"), alert.get("entry"), alert.get("stop"), alert.get("target"))
    return alert if line is None else {**alert, "plain": line}


START = (
    FITNESS_PLAIN,  # the verdict first, as on every first screen
    "What it does: runs two paper strategies at the open and two NIFTY options experiments (Trading ideas), records "
    "the "
    "news as it lands (Events), watches your NSE stocks and the main indices (Market), and finds price zones where "
    "big buyers or sellers acted before, buzzing when the price comes back to one (Zones).",
    "The four tabs at the bottom of a phone: Trading ideas, the home screen; Events; Market, with Flow beside it; "
    "and "
    "Zones, which holds the zone scanner's Board, Chart, Alerts and Research. Settings, Screens can hide Zones.",
    "Auto-run (Settings, on a phone) starts the scanner at 08:30 on trading days and keeps it running overnight, "
    "when the NSE filings the trading ideas check come out. Log in to your broker before 09:00 each trading day: "
    "no app can do that for you, and a notification reminds you.",
    "When the phone buzzes: the first line says Buy idea or Sell idea, where to get in, where to get out if wrong "
    "and where to take profit. Write it down; don't place it.",
    "Is it working? The Data line under the top bar turns amber or red when prices are late, missing or jump. A "
    "PRACTICE pill means the prices are simulated, not the market.",
    "Before any real money: the Practice record on the Alerts tab and the forward test below it must show a profit "
    f"after costs. The forward test started on {REGISTERED_TEXT} and is first judged after {LOOKS[0]} grade-A "
    "trades.",
    "The letter beside a setup (A, B or C) ranks how it looked when the price touched its zone: A top, C lowest. "
    "Even grade A lost money after costs in two years of tests, so a grade is not a buy signal. Grades, above, "
    "explains each one.",
    "Press and hold any label, number or button to see what it means. The ? button at the top opens this guide "
    "and the list of words.",
)

TOP_BAR = (
    ("Tab name (phone)", "The tab you are on, and under it one line on what the tab is for."),
    ("PRACTICE or LIVE", "Which prices you are seeing: simulated practice prices, or your broker's live feed."),
    ("Data line (pulse button on a computer)", "It starts with the exchange time (IST) of the latest price, then says "
     "whether the prices can be trusted right now; tap for details. On a computer the clock is in the top bar."),
    ("Paper only", "The app's verdict on its own alerts, on every screen. On a phone, Why opens the reason in plain "
     "words and the Evidence link."),
    ("Flask (computer)", "Evidence: what the tests measured, and the forward test's rules."),
    ("Sliders", "Settings: data feed, broker login, watchlist, notifications, Telegram."),
    ("?", "This guide, open at the screen you are on."),
)

# The one line under each phone screen's name: what the screen is for. index.html carries them on the buttons that
# open the screens (data-purpose): Trading ideas and Events in the bottom bar, the rest in the sub-tab strip of Market
# and Zones (0.22.0). test_guide keeps the two the same, in the bar's order.
TAB_PURPOSE = {
    "signals": "Paper ideas: what to trade, when, how sure",
    "news": "News from every source, and what it may move",
    "market": "The market and your watchlist, right now",
    "flow": "Where today's money is going, not a signal",
    "board": "Setups near a zone, with option and costs",
    "chart": "Price chart with buyer and seller zones",
    "side": "Today's alerts and how the plans did",
    "research": "How finished plan trades turned out",
}

SCREENS = (
    ("signals", "Trading ideas", "The home screen. Two strategies from earlier research, run here as paper trades on "
     "the live feed of F&O stocks. Each idea says in plain words what to buy or sell, when to get in and when to get "
     "out, the stop rule (none was tested) and the size, and carries a confidence grade, High, Medium or "
     "Experimental, by a fixed rule shown on the tab: its reasons as ticks and crosses, and the research's figures "
     "behind them, by period and check; what the research has not reported shows as not reported and never counts "
     "as passed, a check that cannot apply is left out, and two or more failed checks make an idea Experimental. "
     "Every gap is measured from the last price at 15:29 the session before, as in the "
     "research, so the app must run through 15:30 the day before; a gap read from the official close is shown but not "
     "counted. The results-day short, the main signal (\"works (backtest)\"): a stock filed its results with NSE "
     "overnight and opens less than 2% away; sell at the open, the 5 most traded only. On a day NIFTY opens more than "
     "0.09% below its own 15:29 price it sits out (the weak-open filter). The gap-down rebound buy (the research's "
     "gap fade, buy side only, "
     "(\"paper-trade\"): a stock opens 2-8% lower (3-8% for a NIFTY 50 stock) while the market (the median liquid "
     "stock) opens lower too, with no NSE filing from the company between 15:30 and 09:07 except a fund's NAV; buy at "
     "the pre-open auction price, betting on part of the gap closing, the day's 5 largest gaps only. Both exit at the "
     "15:14 close, the last price before 15:15, ahead of a broker's square-off of intraday (MIS) positions, published "
     "from 15:15 to 15:26 by broker and segment. Ideas come from 09:02, while the pre-open still takes orders, on "
     "Upstox; Kite states the auction price only after the orders close, so its ideas come too late to enter as "
     "tested. Costs are the charges plus 3 bps slippage a side, never less than the research's 17 bps a round trip, on "
     "₹2,00,000 a trade. The registered forward test counts, from 29 Dec 2026, only paper trades made under the "
     "registered settings (each trade carries a fingerprint of them) on nights whose NSE filings the app read without "
     "a gap; trades under changed settings are listed apart. The shadow bucket below it holds two NIFTY options paper "
     "experiments (the expiry-day option skew buy and the expiry-eve range trade, a condor), kept apart and never "
     "counted with it: "
     "each card shows its exact rules, any open paper position and its own result in rupees after costs, first at the "
     "backtest-equivalent fill (t+60s, a minute after the decision, where the research's backtest fills) and then at a "
     "faster fill (t+0). Below them, the option-chain recorder saves NIFTY's options (the current and next weekly, the "
     "13 strikes nearest the money) every 5 seconds from 09:05 to 15:30 into one CSV file a day on the phone, with "
     "Bank Nifty's and India VIX's levels and the best five bids and offers summed beside each row, using your broker "
     "login; Share sends a day's file, and the phone keeps the last 10 days. Paper and market data only: "
     "the app places no order, and nothing here changes a zone alert, a grade or the zone forward test."),
    ("news", "Events", "Live news from every source, day and night: NSE filings; market, economy and company news "
     "from the business outlets; the RBI; and, from abroad, the US Fed, BBC Business and crude-oil news. Each row "
     "says when it came (before the open, market hours, after the close, overnight) and shows three times to the "
     "second: the source's own, when this app recorded it, and the gap. Under the headline, May move lists the "
     "sectors and F&O stocks it touches and why: a stock it names (with good or bad news for it when the wording is "
     "clear), groups that depend on what it is about (crude, the rupee, rates, the monsoon, metals and more, with "
     "which way they usually go), and same-sector peers after results. These are textbook links, not tested by the "
     "app. Beside each stock the app prices you see its move today and since the news came, so you can see whether "
     "the market cares. Tap a sector at the top to see only its news. Share 7 days (Download on a computer) sends "
     "the last 7 days of saved news as a CSV file, each item with the source's time and the time this app recorded "
     "it, and a second file with the price of each stock it names from 2 minutes before to 30 minutes after, where "
     "the app was running to check it. Public news is usually priced within minutes: it is context, and nothing on "
     "this tab changes an alert, a grade or a plan."),
    ("market", "Market", "Your watchlist and the indices at a glance, first of the two screens under Market. On a "
     "phone it opens with the breadth: how many stocks are up today and how many down. Each stock shows its price, "
     "today's change and whether it sits in or near a zone. Tap one for its card: the plan in plain words, the levels, "
     "the option and the reasons. Tap an index to see which sectors and stocks are moving it."),
    ("flow", "Flow", "Beside Market, under the Market tab. Where today's money is going: which sectors and stocks "
     "trade more than usual, and how the index options are positioned. It describes the day; nothing on it was tested "
     "as a reason to trade."),
    ("board", "Board", "First of the zone scanner's four screens under Zones. Every stock setup in or near a zone "
     "right now, with its option, an after-costs verdict and the time left to enter and exit. Research rows, not trade "
     "calls: it shows what the app is watching."),
    ("chart", "Chart", "The price chart of the stock you picked, with its zones drawn on it: green boxes are demand "
     "(buyers), red boxes are supply (sellers), faint ones are broken. Pick a stock on Market first."),
    ("side", "Alerts", "Every buzz of the day. Priority shows the critical and high ones; All shows everything. Each "
     "plan alert starts with its plain line (Buy idea or Sell idea). Seen, Snooze 1h and Mute today quiet it. "
     "Below the list, the Practice record counts how the plan alerts would have done, and the forward test bar "
     "shows how far it has got."),
    ("research", "Research", "How finished plan trades did, split by factor (time, grade, trend and more) and set "
     "against random entries. For learning what works; it never changes the alerts or the forward test."),
    ("evidence", "Evidence", "What two years of backtests measured, with the margin of error on every number, and the "
     "rules of the forward test. The first paragraph is the verdict."),
    ("health", "Data health", "Whether the prices on screen can be trusted: late or missing minutes, stocks with stale "
     "prices, and corporate actions (splits, dividends) that cut a chart."),
    ("settings", "Settings", "Data feed and broker login, watchlist, how you trade the setups, notifications, "
     "calendar, news and Telegram. Fields marked tested rule decide what the forward test measures: the test does not "
     "separate trades made before and after a change, so changing one means the test has to start again. Tools, at "
     "the end, fetches expired NIFTY and Bank Nifty option history from Upstox (read-only, outside market hours) "
     "into the phone's Download/upstox_expired folder; it changes nothing the scanner does."),
)
SCREEN_KEYS = tuple(key for key, _title, _text in SCREENS)

WORDS = (
    ("Zone (demand, supply)", "A price band where a strong move started, so big buyers or sellers acted there "
     "before. Demand (green) sits below the price: buyers may step in again. Supply (red) sits above: sellers "
     "may. The score (0-100) says how strong the zone looked when it formed; fresh means not touched since."),
    ("News gap", "On the Events tab: the time this app recorded an item minus the source's own time (when NSE or "
     "the outlet published it, or when GDELT saw it), to the second. It is the source's delay in listing the item "
     "plus up to one read of this app. Items already out when the app began reading are marked and left out of "
     "the typical gap. By the time news reaches any app the market has often moved."),
    ("May move (Events)", "The sectors and F&O stocks an item touches, and why. Named: the item names the stock; "
     "when its wording is clear company news (an order won, profit up or down, a penalty, an FDA warning) the app "
     "says good or bad news for it. Theme: the item is about something a group of stocks depends on, such as crude "
     "for fuel retailers and airlines, the rupee for IT exporters, or rates for lenders and real estate; the app "
     "shows which way the group usually goes and, when the headline says which way the theme moved, whether that "
     "likely helped or hurt. Same sector: results at one company often move its peers the same way, less strongly. "
     "Textbook links, not tested by the app; the live move beside each stock shows what the market is doing."),
    ("News first", "On the Events tab: the stock a row names moved 0.2% or more between 2 minutes before the app got "
     "the item and 30 minutes after, and at least half of that move came after. If it says price moved first, the "
     "market had the news before you did. From minute 2 is what was left to a fast trade, against a round trip's "
     "costs; it does not say which way to trade."),
    ("Touch", "The price trading back into a zone. The first touch of a fresh zone is what the alerts and the tests "
     "are about."),
    ("Reaction candle", "A candle that shows the zone holding: for a buy, one that dips into demand and closes back "
     "up; for a sell, one that pokes into supply and closes back down. The plans say to wait for one."),
    ("Timeframe (5m, 15m)", "The candle size a zone was found on: 5m means five-minute candles. A zone on a bigger "
     "timeframe covers a longer move."),
    ("Long, short", "Long: you gain if the price rises (buy first). Short: you gain if it falls (sell first, or buy "
     "a put)."),
    ("Bullish, bearish", "The side a setup leans to: bullish looks for a rise (a buy idea), bearish for a fall (a "
     "sell idea)."),
    ("Entry, stop, target", "Entry: the price to get in at. Stop: the price that says the idea was wrong; get out "
     f"there and the loss is 1R. Target: the price to take profit, here {PLAN_RR:g}R, {PLAN_RR:g} times the risk."),
    ("R", "The risk of one trade: the distance from the entry to the stop. A trade stopped out loses 1R; one that "
     "reaches a 2R target makes twice what it risked. Results are in R so a ₹100 stock and a ₹5,000 stock compare "
     "fairly."),
    ("2R, as tested", f"The plan's target sits {PLAN_RR:g} times the risk from the entry because that exit is what "
     "the backtest measured. The next level is shown too; exiting there instead made no measurable difference."),
    ("1:x (next level)", "How far the next price level is, in multiples of the risk: 1:0.8 means it is 0.8 times as "
     "far as the stop, so the price may stall there before the 2R target."),
    ("Grade A, B, C", "A rank of how a setup looked when the price touched its zone: A top, B middle, C low. A is "
     "a first touch in the afternoon (13:00 or later) that passes at least two of three more checks (fast zone, VWAP "
     "side, room to run); B has one of the two; C neither, and every retest is C. Before costs, grade A made "
     f"+{GRADE_EDGE_R['A']:.2f}R a trade on past data (about ₹{GRADE_EDGE_R['A'] * 1000:.0f} for every ₹1,000 "
     f"risked), B +{GRADE_EDGE_R['B']:.2f}R and C +{GRADE_EDGE_R['C']:.2f}R; after costs none of them made money. "
     "A grade is a ranking, not a buy signal. Tap Grades in this guide for the full sheet."),
    ("Critical, high, medium, low", "How loudly an alert reaches you. Your notification setting decides which "
     "tiers buzz (high and above unless you change it); the rest wait in the Alerts list. The tier comes from the "
     "grade and whether the stop is wide enough to cover costs."),
    ("Risk profile", "How you want plans handled: Careful (critical plans only, two a day, stop moved to the entry "
     "after +1R), Tested (the plan exactly as tested) or Bold (held for 3R, up to six a day). It changes which "
     "alerts buzz, never the alerts themselves or the forward test."),
    ("Sweep", "The price pokes past a recent high or low, where many stop orders sit, and comes back inside within "
     "minutes."),
    ("BOS, CHoCH", "Break of structure (BOS): a candle closes beyond the last swing high or low in the trend's "
     "direction, so the trend continues. Change of character (CHoCH): one closes beyond a swing against the trend, "
     "so the trend may be turning."),
    ("PDH, PDL, ORH, ORL", "Yesterday's high and low (previous day high, low) and the high and low of the first "
     "minutes of today (opening range). Levels many traders watch."),
    ("BSL, SSL", "Buy-side liquidity (BSL) sits above a high, where short sellers' stops are; sell-side liquidity "
     "(SSL) sits below a low, where buyers' stops are."),
    ("VWAP", "The day's average traded price, weighted by volume. Above it, today's buyers are in profit on average; "
     "below it, they are not."),
    ("Breadth", "How many stocks are up against how many are down today (▲ up, ▼ down). Mostly up is a broad rally; "
     "mostly down is broad selling."),
    ("Relative volume", "Today's volume so far against a usual day's by the same time: 2.0× means twice as busy as "
     "usual."),
    ("Index drivers", "Which member stocks and sectors are pushing an index up or down today: each one's weight in "
     "the index times its move."),
    ("Call (CE), put (PE)", "A call (CE) gains when the stock rises; a put (PE) gains when it falls. Buying one risks "
     "only what you pay for it (the premium)."),
    ("ATM (at the money)", "A strike is the price an option contract is written at; ATM is the strike nearest the "
     "current price. The app prices the ATM call or put for each plan."),
    ("Lot", "Options trade in lots: a fixed number of shares per contract, set by the exchange. Your risk per trade "
     "setting decides how many lots a plan suggests."),
    ("Expiry", "The day an option contract ends. A stock option still held at the close of expiry day is settled by "
     "delivery: you may have to buy or sell the shares themselves. Close it before then."),
    ("Implied volatility (IV)", "How much movement an option's price already expects. When IV falls, the option "
     "loses value even if the stock moves your way: one point of IV is worth about "
     f"{VOL_POINT_R_MEDIAN:.2f}R of a grade-A plan, more than its average gain."),
    ("India VIX", "The NIFTY move the option market expects over the next 30 days, in % a year. Divide by about 16 "
     "for a day: VIX 13 is about 0.8% a day. Over two years NIFTY moved about "
     f"{VIX_REALISED_RATIO:.2f} of what VIX priced."),
    ("Open interest (OI), walls", "How many option contracts are open at each strike. A strike with far more open "
     "contracts than its neighbours is a wall: sellers there may defend that price. Descriptive, never tested as a "
     "signal."),
    ("Max pain, straddle", "Max pain: the expiry price at which option buyers as a whole would lose most. Straddle: "
     "the price of the ATM call plus put, the move the market expects by expiry. Both describe positioning; neither "
     "was tested as a signal."),
    ("Delta, gamma", "Delta: how much an option's price moves for a ₹1 move in the stock; an ATM option's is about "
     "0.5. Gamma: how fast delta itself changes, shown per 1% move in the stock. On the Flow tab, order-flow delta "
     "is something else: buying minus selling volume today as a share of all of it, an estimate."),
    ("Pin", "On expiry day, the strike near the price with the most open interest, where the price is said to be "
     "pulled. Over two years of NIFTY and BANKNIFTY expiries, closes were no nearer the pin than the ATM strike of "
     "the evening before: a description, not a forecast."),
    ("Spread, bps", "The spread is the gap between the price you can buy at (ask) and sell at (bid); you pay it on "
     "every trade. bps are hundredths of a percent: 10 bps is 0.1%."),
    ("Tick, fill", "A tick is the smallest step a price can move on the exchange. A fill is the price your order "
     "actually trades at; the futures estimates assume each fill is one tick worse than the price on screen."),
    ("After costs", "What is left after brokerage, exchange and SEBI charges, GST, stamp duty, STT and the spread. On "
     "a small intraday move costs can eat the whole gain; every after-costs number here is an estimate."),
    ("Edge", "The average gain a trade, in R, over many trades. A small edge before costs can turn negative once "
     "costs are paid, which is what the tests found here."),
    ("Expectancy", "The average result of a trade, wins and losses together. A negative expectancy loses money "
     "over many trades even though some of them win."),
    ("± (margin of error)", "How far the true average could be from the one shown, from luck alone (SE, the "
     "standard error, is the same thing). +0.10R ± 0.05 "
     "means the truth is likely between 0.00R and +0.20R (twice the margin either side). With trades from one day "
     "only it cannot be measured, and the app shows a dash."),
    ("|z|", "How many margins of error a result is from zero. Below about 2 it could be luck; the Evidence and "
     "Research screens use it before calling a difference real."),
    ("Clustered", "Trades on the same day, or in the same stock, tend to win or lose together, so the margin of "
     "error counts them as fewer independent pieces of evidence. It makes the ± wider, and more honest."),
    ("Correlation", "How closely two things move together: from −1 (opposite ways) through 0 (unrelated) to +1 "
     "(in step)."),
    ("Held-out", "Tested on stocks or years the rules were not designed on, so a result is not just the rules "
     "fitting old data."),
    ("Design year", "The year of data the rules were built on. Results there flatter the rules, so the app also "
     "reports held-out stocks and years."),
    ("Confidence (High, Medium, Experimental)", "How far the research's evidence backs a trading idea, by a fixed "
     "rule. High: positive after costs in both test periods (the one the rules were picked on, and a later one kept "
     "untouched), every robustness check that applies passed, at least 100 trades in the untouched period, and "
     "today's setup inside what was tested. Medium: positive in both, but one check failed or was not reported, too "
     "few trades, or today not yet known to match. Experimental: two or more checks failed, a shadow-bucket idea, "
     "today outside what was tested, or not positive in both. A check that cannot apply (n/a, such as another market "
     "for a rule on single stocks) is left out; not reported never counts as passed; no grade is a percentage."),
    ("Robustness checks", "Tests of whether a backtest's profit is real or luck: the deflated Sharpe (still good "
     "after allowing for the many versions tried), placebo dates (the same rule on random days makes nothing), the "
     "bootstrap (resampled trades stay above zero), slower fills, another market, and significance (a t-statistic "
     "of at least 1.96)."),
    ("Forward test", f"The app's test on live prices from {REGISTERED_TEXT}: every grade-A alert is scored after "
     "costs as if you had traded it, with no money at risk. It is judged after "
     f"{LOOKS[0]} grade-A trades, then at {', '.join(str(n) for n in LOOKS[1:-1])} and {LOOKS[-1]}, and stops "
     "early only when it is clearly losing or clearly winning. Changing a tested rule in Settings spoils it: trades "
     "made under the old and the new rule would be counted together."),
    ("Protocol, registration", f"The forward test's written rules, fixed on {REGISTERED_TEXT} before any result "
     "was seen, so the verdict cannot be fitted afterwards. Acting on a Research finding means writing a new "
     "registration and starting a new test."),
    ("Practice", "Simulated prices (the Simulator feed) or practice option quotes. The PRACTICE pill shows it; "
     "practice results never count in the forward test."),
    ("bps (basis points)", "A hundredth of a percent: 100 bps is 1%. The Trading ideas tab gives each paper trade's "
     "result in bps after costs, so +50 bps on a ₹2,00,000 trade is ₹1,000, and costs of 17 bps are ₹340."),
    ("Pre-open auction", "From 09:00 to 09:07 NSE collects orders without trading, then at about 09:08 matches them "
     "at one price, the official open. Upstox shows the price it would match at while orders come in; Kite shows it "
     "only after. The Trading ideas tab's results-day short and gap-down rebound buy enter at that price, so their "
     "ideas have to come "
     "before 09:07."),
    ("Paper trading", "Writing a trade down instead of placing it, then checking how it would have done. The "
     "Practice record does this for every plan alert."),
    ("Stale", "A price that has not updated for a while. Don't act on a plan whose price is stale."),
    ("Gaps, corporate actions", "A gap is a stretch of minutes with no price from the feed for a stock. A "
     "corporate action (a split, bonus or demerger) changes a stock's price overnight; the app cuts the stock's "
     "history at such a jump, so old zones are not compared with the new price."),
    ("Cooldown, digest", "After a stock buzzes, the cooldown keeps it quiet for a few minutes (5 unless you change "
     "it). Alerts held back by the cooldown or the hourly cap go into the digest, sent at the interval you choose in "
     "Settings or only when you ask for it."),
    ("Measured, estimate", "Measured: counted on real prices, such as how the stock moved after each alert. "
     "Estimate: worked out with assumed costs, fills or volatility, because past intraday option prices are not "
     "available. Every option and after-costs figure here is an estimate."),
)


# ----- the grades, explained -------------------------------------------------------------------------------------
# The rules are insights.grade_of's and the numbers evidence's, restated: nothing here changes a grade.
_AFTERNOON = f"{AFTERNOON_SEC // 3600:02d}:00"


def _per_1000(r: float) -> str:
    return f"{'+' if r >= 0 else '−'}₹{abs(r) * 1000:,.0f}"


CHECKS_PLAIN = (
    ("time", "Afternoon", f"The price touched the zone at {_AFTERNOON} or later. In the study that set the grades, "
     "afternoon touches did about three times better than morning ones; on stocks and years the rule was not set "
     f"on they still did better, by less (Why {_AFTERNOON}?)."),
    ("tf_low", "Fast zone", "The zone is on the fastest timeframe the app watches (5 minutes unless you changed it). "
     "Fast zones did better than slow ones."),
    ("vwap", "VWAP side", "For a buy idea the price is above VWAP (the day's average price, weighted by volume); for "
     "a sell idea, below it. The weakest check: it helped only a little."),
    ("room", "Room to run", f"The first level in the way is at least {PLAN_RR:g}R from the entry, so the target is "
     "not blocked."),
    ("fresh", "First touch", "The zone has not been touched since it formed. A retest is never above C: the study "
     "measured first touches only."),
)
GRADES_PLAIN = (
    ("A", "Top", f"A first touch at {_AFTERNOON} or later that passes at least two of: fast zone, VWAP side, room "
     "to run.",
     "Grade-A plans are the only ones that buzz at the default setting (critical or high), and only when the stop is "
     "wide enough for costs. Watch it, write the plan down, paper-trade it."),
    ("B", "Middle", f"A first touch at {_AFTERNOON} or later, or one that passes two of the three core checks (fast "
     "zone, VWAP side, room to run), but not both.",
     "Background: it sits in the low tier and does not buzz unless you set notifications to low."),
    ("C", "Low", f"A first touch before {_AFTERNOON} that passes fewer than two of the core checks (fast zone, VWAP "
     "side, room to run), and every retest of a zone touched before.",
     "Background, like B."),
)
TIERS_PLAIN = (
    ("Critical", "A grade-A plan touched before 15:00 whose stop is wide enough that its estimated result after costs "
     "is clearly above zero (with options: a liquid contract, volatility not too high). Buzzes."),
    ("High", "A grade-A plan whose after-costs estimate is only just above zero, whose costs are unknown, whose "
     "option is thin or dear, or that comes after 15:00; also when the zone behind a grade-A plan breaks. Buzzes at "
     "the default setting."),
    ("Medium", "A grade-A plan whose costs take its whole edge (a narrow stop), and breakouts of yesterday's high or "
     "low on an index. Listed; it does not buzz at the default setting."),
    ("Low", "Everything else: grade B and C, plans after the 15:25 square-off, new zones, sweeps and other events. "
     "Listed only."),
)


def grade_reason(passed: Iterable[str]) -> str:
    """Why a setup has its grade, in one sentence: ``insights.grade_of``'s rule read out for the checks it passed
    (test_guide keeps the two in step for every combination of checks)."""
    passed = set(passed)
    if "fresh" not in passed:
        return "The zone was touched before, and a retest is always grade C."
    core = sum(1 for key in CORE_CHECKS if key in passed)
    if "time" in passed:
        return (f"Afternoon touch with {core} of the 3 core checks, so grade A." if core >= 2 else
                f"Afternoon touch, but {core} of the 3 core checks (A needs two), so grade B.")
    if core >= 2:
        return f"{core} of the 3 core checks, but before {_AFTERNOON} (A needs the afternoon), so grade B."
    return f"Before {_AFTERNOON}, with {core} of the 3 core checks, so grade C."


def grade_sheet() -> dict[str, Any]:
    """What A, B and C mean, the checks behind them, what each made, and what to do with one."""
    grades = []
    for grade, word, rule, use in GRADES_PLAIN:
        r = GRADE_EDGE_R[grade]
        grades.append({"grade": grade, "word": word, "rule": rule, "use": use, "edge_r": r, "n": GRADE_N[grade],
                       "before": f"{r:+.2f}R a trade before costs: about {_per_1000(r)} for every ₹1,000 risked "
                                 f"({GRADE_N[grade]:,} past trades)."})
    futures, cash = GRADE_A_NET["futures"][0], GRADE_A_NET["cash"][0]
    return {
        "lead": ("A, B and C rank how a setup looked when the price touched its zone, by five checks: A is the top "
                 "of three, C the lowest. A grade is a ranking, not a buy signal: even grade A lost money after "
                 "trading costs in two years of tests."),
        "grades": grades,
        "after_costs": (f"After costs, grade A made about {_per_1000(futures)} per ₹1,000 risked in futures and "
                        f"{_per_1000(cash)} in cash (options: between −₹110 and −₹10 at a 1% spread). B and C made "
                        "too little before costs to cover any of them."),
        "checks": [{"key": key, "name": name, "label": CHECK_LABELS[key], "text": text}
                   for key, name, text in CHECKS_PLAIN],
        "r": (f"R is the risk of one trade: the distance from the entry to the stop. Risk ₹1,000 and get stopped out: "
              f"−1R, −₹1,000. Reach the {PLAN_RR:g}R target: +{PLAN_RR:g}R, +₹{PLAN_RR * 1000:,.0f}. Results are in R "
              "so a ₹100 stock and a ₹5,000 stock compare fairly."),
        "none": ("No grade: an index (zone trades lost money on all six indices), or no zone near the price. The "
                 "card then shows no plan."),
        "tiers": [{"tier": tier, "text": text} for tier, text in TIERS_PLAIN],
        "doing": ("What to do with a grade: treat A as worth watching, not as buy. Write the plan down and don't "
                  "place it until the Practice record and the forward test show a profit after costs."),
        "short": "Even grade A lost money after costs in tests: a grade ranks setups, it is not a buy signal.",
        "why_time": why_time(),
    }


def _hour_rupees(r: float) -> str:
    return "about ₹0" if abs(r) < 0.005 else _per_1000(r)


def why_time() -> dict[str, Any]:
    """Why grade A needs the afternoon: what a touch made by the hour it came (``evidence.EDGE_BY_HOUR``)."""
    before, after = AFTERNOON_SPLIT["before"][0], AFTERNOON_SPLIT["after"][0]
    gap, gap_se = AFTERNOON_SPLIT["gap"]
    total = AFTERNOON_SPLIT["before"][2] + AFTERNOON_SPLIT["after"][2]
    return {
        "title": f"Why {_AFTERNOON}?",
        "text": (f"Grade A needs a touch at {_AFTERNOON} or later because afternoon touches did better. In the study "
                 "that set the grades they did about three times better than morning touches, in both halves of the "
                 f"year. On {total:,} touches from stocks and years the rule was not set on, the afternoon still came "
                 f"out ahead, by less: about {_per_1000(after)} against {_per_1000(before)} for every ₹1,000 risked, "
                 f"before costs. That gap ({_per_1000(gap)}) is under twice its margin of error (±₹"
                 f"{gap_se * 1000:,.0f}): a lean, not a law."),
        "hours": [{"from": lo, "to": hi, "r": r, "se": se, "n": n, "rupees": _hour_rupees(r),
                   "afternoon": lo >= _AFTERNOON} for lo, hi, r, se, n in EDGE_BY_HOUR],
        "axis": "What one touch made, for every ₹1,000 risked, before costs, by the hour it came (all grades).",
        "note": (f"{_AFTERNOON} is a round line, not a switch: 12:00 to 13:00 did as well as the afternoon, and the "
                 "first 45 minutes after the open did worst. A likely reason, not tested: the morning is still "
                 "settling the overnight news and the opening gap, so zones get run over; by midday the day's range "
                 "and VWAP are set. A morning setup can still be grade B, never A. The app keeps "
                 f"{_AFTERNOON}: moving the line after seeing these numbers would fit it to the past, and the forward "
                 "test checks the rule as it was set."),
    }


WHY_WORDS = ("why", "time", "13", "13:00", "afternoon")  # /grades why: the afternoon check's reason


def grades_text(part: str | None = None) -> str:
    """What A, B and C mean (Telegram /grades); ``/grades why`` answers why grade A needs the afternoon."""
    sheet = grade_sheet()
    why = sheet["why_time"]
    if part is not None and part.lower() in WHY_WORDS:
        hours = "\n".join(f"- {h['from']}-{h['to']}: {h['rupees']}" for h in why["hours"])
        return f"{why['title']}\n\n{why['text']}\n\n{why['axis']}\n{hours}\n\n{why['note']}"
    grades = "\n\n".join(f"{g['grade']} ({g['word'].lower()}): {g['rule']} {g['before']} {g['use']}"
                          for g in sheet["grades"])
    checks = "\n".join(f"- {c['name']}: {c['text']}" for c in sheet["checks"])
    tiers = "\n".join(f"- {t['tier']}: {t['text']}" for t in sheet["tiers"])
    return (f"What the grades mean\n\n{sheet['lead']}\n\n{grades}\n\n{sheet['after_costs']}\n\nThe five checks\n"
            f"{checks}\n{why['title']} Send /grades why.\n\nR, in rupees\n{sheet['r']}\n\nHow loud an alert is\n"
            f"{tiers}\n\n{sheet['doing']}")


def guide_payload() -> dict[str, Any]:
    """The guide as the screens show it."""
    return {
        "start": list(START),
        "top_bar": [{"label": label, "text": text} for label, text in TOP_BAR],
        "screens": [{"key": key, "title": title, "text": text} for key, title, text in SCREENS],
        "words": [{"term": term, "text": text} for term, text in WORDS],
        "grades": grade_sheet(),
        "registered": REGISTERED, "tested_rules": TESTED_RULES,
    }


def start_text() -> str:
    """The first message a newcomer reads (Telegram /start)."""
    return "Start here\n\n" + "\n\n".join(START)


def guide_text() -> str:
    """What each screen of the app is for (Telegram /guide)."""
    return "What each screen is for\n\n" + "\n\n".join(f"{title}: {text}" for _key, title, text in SCREENS)


def _tokens(term: str) -> set[str]:
    return {t for t in re.split(r"[^0-9a-z±]+", term.lower()) if t}


def words_text(query: str | None = None) -> str:
    """One term's meaning, or the list of terms (Telegram /words)."""
    if not query:
        names = "\n".join(f"- {term}" for term, _text in WORDS)
        return f"Words the app uses (send /words and a word, e.g. /words vwap):\n{names}"
    q = query.strip().lower()
    hits = ([w for w in WORDS if q in _tokens(w[0])] or [w for w in WORDS if w[0].lower().startswith(q)]
            or [w for w in WORDS if q in w[0].lower()])
    if not hits:
        return f"No term matches {query!r}. Send /words for the list."
    return "\n\n".join(f"{term}: {text}" for term, text in hits[:3])
