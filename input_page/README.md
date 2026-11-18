# LPL Client Intake

A browser-based form for recording a client’s current position before an investment transition assessment.

Open index.html in a browser. The form starts empty. Enter the client details, add each current holding from the type list, then continue to the proposed investments. The proposed step lets you build several proposals (use + Add proposal) to compare. Each proposal starts as a copy of the current holdings: change a type or amount, set an amount to 0 to sell it all, or add a new purchase. A row keeps the ID of the current holding it replaces (`replaces`); new purchases have none. Select Export client inputs to download a JSON file with `current_holdings` and `proposed_options` (one entry per proposal, each with its own `holdings`).

Amounts use USD. The export stores percentages as decimal rates and missing values as null. Entries are saved in this browser so they can be restored later. Files can be imported as JSON (same format as the export) or CSV.

https://portfolio-lab-malank-1111.lunarhorn1.chatgpt.site/