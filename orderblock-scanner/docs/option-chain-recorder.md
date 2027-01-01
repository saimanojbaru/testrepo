# NIFTY option-chain recorder (0.21.0; streamed prices from 0.24.0)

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

* **One snapshot every 5 seconds**, for all its contracts at once, from the broker the app is logged in with. Each
  price comes from one of two places, and the `source` column says which:
  * `stream`: from 0.24.0, between 09:15 and 15:10 on trading days, from a live option stream on a connection of
    its own (below).
  * `request`: Upstox's full market quote, or Kite's quote, asked for in one request. This is every price before
    09:15 and after 15:10, every price while the stream is off or not live, and any contract the stream has not
    sent yet.
* **Market data only.** No file in the engine names a broker order endpoint, and a test (`tests/test_chainrec.py`)
  fails if one ever does.
* **The stock feed is unchanged.** Its connection, its watch list and its code are as before, so the registered
  forward test reads the same feed. The option stream is a separate connection.
* **Off on the practice feed**, whose prices are made up. It is also off while the feed is not running: log in to the
  broker in Settings. It runs whether the Trading ideas switch is on or off.
* **A failed snapshot** is tried again in the next 5 seconds. After 3 failures in a row, it tries every 30 seconds
  until one works. The Trading ideas tab shows the failure and its reason.

## The file

* **One CSV a day**, named `nifty-chain-YYYY-MM-DD.csv`. It is kept in the app's own storage (`chain/` beside
  `settings.json`). The header is the first line, and rows are added as the day goes on.
* **Size**: about 240,000 rows a day; about 34 MB a day from 0.26.0, about 27 MB before (estimated from a typical
  row, not measured on a phone). The phone keeps the newest 10 days and deletes older ones when a new day starts, so
  the files can use up to about 340 MB.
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
| `source` | `stream` or `request`: where this row's price came from (0.24.0) |
| `banknifty` | Bank Nifty's index level at the snapshot, from the same request or the stream; empty when not priced (0.26.0) |
| `vix` | India VIX at the snapshot, the same way; empty when not priced (0.26.0) |
| `bid_qty5` | Quantity on the best five bids, summed, in units; empty when the broker sent no book or no bids (0.26.0) |
| `ask_qty5` | Quantity on the best five offers, summed, in units; empty when the broker sent no book or no offers (0.26.0) |

If the broker does not price a contract in a snapshot, that contract has no row for it. Nothing is filled in. A day's
file begun by 0.23.0 or earlier keeps its 14 columns, without `source`, to the end of that day, and one begun by
0.24 or 0.25 keeps its 15, without the last four. The next day's file has 19.

## The option stream (0.24.0)

* **What**: a live market-data stream for the snapshot's contracts, NIFTY (from 0.26.0 also Bank Nifty and India
  VIX) and any shadow legs, in the broker's full
  mode (last price, best bid and ask with their quantities, volume, open interest and last trade time). Upstox: its
  V3 market-data feed. Kite: its ticker, in full mode, by instrument token. Market data only.
* **When**: 09:15 to 15:10 IST on trading days. It connects only after the stock feed has been connected for a
  minute, and it closes at 15:10, before the registered ideas' 15:14 close. Outside those times every price is a
  request.
* **When a price is streamed**: only while the stream is connected, has sent something in the last 5 seconds, and
  is no more than 3 seconds behind the broker's own clock, and only for a contract it has sent since it connected.
  Otherwise that snapshot asks for it in the request, as before. It goes back to the stream by itself once the stream
  is live again.
* **The stock feed comes first.** If the stock feed drops while the stream runs, the stream closes for the rest of
  the day. On Upstox's standard plan a user may hold 2 connections, and the stock feed's reconnect must find one
  free. A stop of the app closes the stream before the stock feed.
* **Limits**: at most 3 connections a day. A reconnect after a drop waits 30 seconds, then 60. A refusal from the
  broker, or a close within 10 seconds of opening, stops it for the day. Each Settings save while it runs restarts
  the scanner, so it reconnects too and uses one of the 3.
* **Off**: Settings, Trading ideas, *Stream NIFTY option prices*. Off, every price is a request, as in 0.23.0.
* **On the tab**: the recorder card says where the prices come from now and counts today's streamed and requested
  prices. Telegram `/strategies` adds the same line.
* **Mobile data** with the stream is not measured yet.

## The shadow bucket's fills come from the same quotes

The shadow bucket needs quotes at set moments: the condor's 15:20 decision, the skew buy's (wing ratio's) decisions on expiry day
(12:01:00, 12:06:00 ... 14:51:00, from 0.21.1), each fill's second look a minute later, and each exit. At each of those moments, its legs are added to that
moment's snapshot. One snapshot serves both, so the rows written are the exact quotes its paper fills used, and
each kept quote's `src` says whether it was streamed or requested. The condor's 15:20 moments and any exit after
15:10 are always requests. Legs
outside the 13 strikes, such as the condor's wings 500 points away, are recorded only at those moments. Such a
snapshot can fall within the same 5 seconds as the regular one.

## Network and limits

* **Mobile data**: about 10 KB of compressed reply a snapshot, so roughly 45-50 MB a day. This is an estimate,
  not a measurement on the phone.
* **Rate limits**: Upstox allows 2,000 quote requests in 30 minutes, and the recorder uses at most 360. Kite allows
  one quote request a second, and the recorder uses at most one every 5 seconds. While the stream prices every
  contract, a snapshot asks for none.
* **The app must be running and logged in from 09:05.** The broker's login lasts one day, so log in each morning
  before 09:05. Turn battery optimisation off for the app, so the phone does not stop it.
* **Gaps stay gaps.** If the phone has no network, the snapshots for that time are missing. Nothing is filled in
  afterwards.
* **Spacing**: snapshots are about 5 seconds apart, not exactly. Each row's time is when its reply came.

## Bank Nifty, India VIX and the five-level book (0.26.0)

Asked by the research-lab channel on 1 Jan 2027, so intraday news reactions can be studied against the book, not
only the last trade. The four columns at the end of each row (see *Columns*) are new; a day's file begun by an older
version keeps its layout to the end of the day (14 columns from 0.21-0.23, 15 from 0.24-0.25, 19 from 0.26.0).

* **Bank Nifty and India VIX are index levels, not options.** No Bank Nifty option is recorded, so Bank Nifty
  options still have no recorded bid or ask. The two levels ride with NIFTY: in the snapshot's request, and on the
  option stream while it is live, which subscribes them as it does NIFTY (2 of its 300 keys a day). On Kite it
  subscribes them by their index tokens, 260105 and 264969, beside NIFTY's 256265, so while the stream prices
  everything a snapshot still asks for nothing. An index the broker does not price in a snapshot is left empty there,
  never carried over from an earlier one.
* **The five-level quantities are for the NIFTY options already recorded**: the quantity on the best five bids and
  on the best five offers, each summed. The stream fills them (Upstox and Kite full mode both send five levels; a
  deeper book counts its best five) and so does the request (the `depth` lists, empty levels skipped).
* **Size**: about 34 MB a day instead of about 27, roughly a fifth more (estimated from a typical row).
* Market data only: no orders. Nothing else changes: no rule, count, fingerprint, stream setting or stock-feed
  subscription.
