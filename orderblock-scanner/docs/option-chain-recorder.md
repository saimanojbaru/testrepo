# NIFTY option-chain recorder (0.21.0)

The app records NIFTY's option chain on the phone, read-only, with the broker login it already has. It saves one CSV
file a day, and the Trading ideas tab shares it. It is market data for research. It places no order and sends no alert.
Not financial advice.

## What it records, and when

* **Contracts**: NIFTY calls and puts of the current weekly expiry and the next one. Each snapshot takes the 13
  strikes nearest the money: the strike nearest NIFTY (50-point steps) and 6 on each side. That is 52 contracts a
  snapshot.
* **NIFTY itself**: asked for in the same request, so each row's `spot` is the exchange's value at that moment.
* **When**: a snapshot every 5 seconds from 09:05:00 to 15:30:00 IST, both included, on trading days. The app knows
  only the fixed-date exchange holidays (26 Jan, 14 Apr, 1 May, 15 Aug, 2 Oct, 25 Dec). On a holiday whose date
  moves, such as Holi or Diwali, it records the frozen last prices, and `last_trade_epoch` shows how old they are.
* **Before 09:15** the options do not trade. Those rows carry the last price from the session before, and the book is
  usually empty.
* **The strikes follow NIFTY.** Each snapshot centres on NIFTY at that moment, so a strike can enter or leave the file
  during the day. An expiry counts until its own 15:30. On expiry day that week's contracts are recorded until the
  close.

## How

* **One request a snapshot**, for all its contracts at once. It goes to the broker the app is logged in with:
  Upstox's full market quote, or Kite's quote. These are quote requests only. No file in the engine names a broker
  order endpoint, and a test (`tests/test_chainrec.py`) fails if one ever does.
* **Asked, not streamed.** The live stream and its watch list are unchanged, so the registered forward test reads
  the same feed as before.
* **Off on the practice feed**, whose prices are made up. It is also off while the feed is not running: log in to the
  broker in Settings. It runs whether the Trading ideas switch is on or off.
* **A failed snapshot** is tried again in the next 5 seconds. After 3 failures in a row, it tries every 30 seconds
  until one works. The Trading ideas tab shows the failure and its reason.

## The file

* **One CSV a day**, named `nifty-chain-YYYY-MM-DD.csv`. It is kept in the app's own storage (`chain/` beside
  `settings.json`). The header is the first line, and rows are added as the day goes on.
* **Size**: about 240,000 rows and 25 MB a day. The phone keeps the newest 10 days and deletes older ones when a new
  day starts, so the files can use up to about 250 MB.
* **Sharing**: Trading ideas tab, *Option-chain recorder*. Each day is listed with its size and a **Share** button. Share
  opens the Android share sheet (Drive, Gmail, Files and so on). On the desktop the button is **Download**. Today's
  file can be shared while it is still being written: the copy ends at the last complete row.
* **Telegram** `/strategies` adds one line: the recorder's state and today's file size.

## Columns

| Column | Meaning |
|---|---|
| `time` | When the broker's reply came, IST, `HH:MM:SS` |
| `epoch` | The same moment, Unix seconds |
| `spot` | NIFTY then: the broker's index quote from the same request, else the live feed's last price |
| `expiry` | The contract's expiry date, `YYYY-MM-DD` |
| `strike` | Strike price |
| `type` | `CE` or `PE` |
| `ltp` | Last traded price |
| `bid` | Best bid; empty when the book has no bid |
| `bid_qty` | Quantity at the best bid, in units (not lots), as the broker reports it |
| `ask` | Best ask; empty when the book has no ask |
| `ask_qty` | Quantity at the best ask, in units |
| `oi` | Open interest, in units, as reported |
| `volume` | Volume traded today, in units, as reported |
| `last_trade_epoch` | Time of the last trade, Unix seconds; empty when the broker sends none |

If the broker does not price a contract in a snapshot, that contract has no row for it. Nothing is filled in.

## The shadow bucket's fills come from the same quotes

The shadow bucket needs quotes at set moments: the condor's 15:20 decision, the skew buy's (wing ratio's) decisions on expiry day
(12:01:00, 12:06:00 ... 14:51:00, from 0.21.1), each fill's second look a minute later, and each exit. At each of those moments, its legs are added to that
moment's snapshot. One request serves both, so the rows written are the exact quotes its paper fills used. Legs
outside the 13 strikes, such as the condor's wings 500 points away, are recorded only at those moments. Such a
snapshot can fall within the same 5 seconds as the regular one.

## Network and limits

* **Mobile data**: about 10 KB of compressed reply a snapshot, so roughly 45-50 MB a day. This is an estimate,
  not a measurement on the phone.
* **Rate limits**: Upstox allows 2,000 quote requests in 30 minutes, and the recorder uses 360. Kite allows one quote
  request a second, and the recorder uses one every 5 seconds.
* **The app must be running and logged in from 09:05.** The broker's login lasts one day, so log in each morning
  before 09:05. Turn battery optimisation off for the app, so the phone does not stop it.
* **Gaps stay gaps.** If the phone has no network, the snapshots for that time are missing. Nothing is filled in
  afterwards.
* **Spacing**: snapshots are about 5 seconds apart, not exactly. Each row's time is when its reply came.
