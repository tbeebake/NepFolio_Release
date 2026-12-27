# NEPSE broker totals

What each broker bought and sold of each share, session by session, since January 2024. The NepFolio app reads these files.

`index.json` lists the complete sessions and the brokers. `SYMBOL/YEAR.json` maps a date to a flat list of broker, shares bought, rupees paid, shares sold and rupees received.

Added up by `broker_totals.py` from the floorsheets in [yonepse](https://github.com/Shubhamnpk/yonepse) (MIT licence). Unofficial, and may be late or wrong.
