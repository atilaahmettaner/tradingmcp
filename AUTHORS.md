# Authors

TradingMCP is maintained by Ahmet Taner Atila ([atilaahmettaner](https://github.com/atilaahmettaner)).

The people below wrote commits that were merged into this project through pull requests,
or opened those pull requests. They are listed in the order in which the first pull
request with their work was merged. Each row describes the contribution as it was merged;
the code has changed since, and not all of it is still in the project. Pull request
numbers refer to this repository.

| Contributor | Contribution | Pull requests |
|---|---|---|
| Ferdinand ([ferper04](https://github.com/ferper04)) | NYSE support. | #2 |
| [adalard](https://github.com/adalard) | KLSE and HKEX stock listings, Bitget exchange. | #5 |
| [galal-shaban](https://github.com/galal-shaban) | Egyptian Exchange (EGX) support: dedicated tools, index data, sector scanner, a stock decision engine with 23 indicators, Fibonacci retracement and trade setups. In the 0.9.0 code-review remediation: correctness fixes, strict input validation, a consistent error contract, backtest metric fixes, and the CI test workflow. | #11, #94 |
| Galal Shaban ([Galileo103](https://github.com/Galileo103)) | Opened the pull requests for Egyptian Exchange (EGX) support and for the 0.9.0 code-review remediation. In the second: smart-money indicators, an EGX index data update, and a clearer error for symbols that exist only as charts. | #11, #94 |
| [davidcdwu](https://github.com/davidcdwu) | Previous close taken from candle data instead of unreliable quote fields. | #13 |
| Winter ([muyexi](https://github.com/muyexi)) | Corrected the client configuration example in the README (uvx arguments and full path). | #14 |
| Robbie P. Cheng ([cprobbie](https://github.com/cprobbie)) | ASX stock list. | #16 |
| Andrew Barnes ([Bortlesboat](https://github.com/Bortlesboat)) | Timeframe input normalisation (1d/1w/1m casing) with tests. | #17 |
| [jamin599](https://github.com/jamin599) | China A-share market support (SSE and SZSE). | #20 |
| Kent Chen ([iamcxa](https://github.com/iamcxa)) | Taiwan Stock Exchange (TWSE/TPEX) support, NYSE Arca ETF exchange aliases, Taiwan index aliases, Codex plugin metadata. | #23, #27, #30, #31 |
| [elsahafy](https://github.com/elsahafy) | Retry and a short cache for transient scanner failures, replacement of dead news feeds, request throttling, three backtest strategies (rsi_pullback, keltner_breakout, triple_ema), the structured error envelope, bounded HTTP timeouts with a stale fallback, fast-fail for batched scans, and the conversion of seven tools to async with a stress test suite. | #32, #33, #34, #38, #39, #47, #48, #49 |
| [Drmachado0](https://github.com/Drmachado0) | ATR value populated in coin analysis. | #37 |
| [osob84](https://github.com/osob84) | TADAWUL (Saudi Arabia) market support. | #41 |
| [Shequiljames](https://github.com/Shequiljames) | Futures market data tools. | #50 |
| J A W ([itsjawreal](https://github.com/itsjawreal)) | Clear error for a missing symbol argument. | #70 |
| Josep Oriol Carné ([joor0x](https://github.com/joor0x)) | Validation of capital and cost inputs in the backtest tools. | #65 |
| Bao Nguyen (Bob) ([nnqbao](https://github.com/nnqbao)) | Capped supported Python versions below 3.14. | #64 |
| Björn Sigurbergsson ([bjoernls](https://github.com/bjoernls)) | Fixed the Donchian breakout strategy, which could never trigger. | #71 |
| [27qtk5t425-pixel](https://github.com/27qtk5t425-pixel) | Pinned the MCP SDK to a range that imports (>=1.14.0, <2). | #85 |
| [ferhat-pixel](https://github.com/ferhat-pixel) | Corrected exchange codes in the futures watchlist. | #98 |
| [Zulimon](https://github.com/Zulimon) | European and Canadian exchange routing. | #95 |
| [luivc1](https://github.com/luivc1) | pip and certifi upgrade in the Docker image after a CA incident. | #125 |
| Rizwan Ali ([inov8ing](https://github.com/inov8ing)) | Pre-market change measured from the last regular close before the open. | #123 |
| dajiaohuang | Rejected non-finite capital values in the backtest tools. | #133 |
| [rajanski](https://github.com/rajanski) | docker-compose passes `.env` into the container. | #132 |

## Reports

These people reported problems in enough detail that a fix or a documentation change followed.

| Reporter | Report | Issue |
|---|---|---|
| [wyh4444](https://github.com/wyh4444) | Server start timeout on Windows, with the steps that resolved it. | #24 |
| Yassine Senhaji ([Loryo80](https://github.com/Loryo80)) | An error contract applied to only some of the tools, and tools that blocked the event loop. | #76, #77 |
| [Dcherukuri](https://github.com/Dcherukuri) | Root cause and fix for seven tools hanging under the stdio server. | #91 |
| Robert Tidball ([roberttidball](https://github.com/roberttidball)) | A copy of this repository under another account whose npm dependencies are listed as malicious packages. | #101 |
| Omar Hazem ([OmarHazem123](https://github.com/OmarHazem123)) | Pre-market change measured from the wrong close before the open. | #120 |
