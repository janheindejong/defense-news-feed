# Feeds

Shared feeds: generic defence and security news, scored by every topic of TNO
Defence, Safety & Security. Feeds that only serve one division or topic go in
its own `config/divisions/<division>/feeds.md` or `config/topics/<slug>/feeds.md`.

The pipeline reads every table row below (`| Name | URL | Notes |`). One feed
per row; keep the three columns. The headings and the text outside the tables
are only there for humans.

- **Name**: shown in the front-end and the digest.
- **URL**: the RSS/Atom feed URL. Must be unique.
- **Notes**: free text for humans; ignored by the pipeline.

Removing a row deactivates the feed (its articles are kept).

Google News searches are used for sites without a working RSS feed (`site:`
queries) and for subject searches. Keep `when:7d` in those queries, otherwise
Google returns results that are years old.

## Netherlands

| Name | URL | Notes |
|------|-----|-------|
| Defensie.nl | https://news.google.com/rss/search?q=site:defensie.nl+when:7d&hl=nl&gl=NL&ceid=NL:nl | Dutch MoD news; defensie.nl has no RSS feed |
| Dutch Defence Press | https://feeds.feedburner.com/dutchdefencepress/DDPNL | Dutch defence news site; low volume |
| Marineschepen.nl | https://news.google.com/rss/search?q=site:marineschepen.nl+when:7d&hl=nl&gl=NL&ceid=NL:nl | Dutch navy news (ships, programmes, rMCM, Damen); no RSS feed of its own; low volume |
| Google News: TNO | https://news.google.com/rss/search?q=TNO+(defence+OR+defense+OR+military)+when:7d&hl=en-US&gl=US&ceid=US:en | TNO itself in the news |

## Dutch business press

Only FD's defence news (Dutch defence industry, budgets and procurement): a
Google News search with Dutch defence keywords, because its own RSS feed would
add hundreds of unrelated articles a week. General Dutch news outlets (NOS,
NU.nl, NRC, de Volkskrant) are left out on purpose: the readers see their big
stories anyway. FD is partly behind a paywall, so the full text of a selected
article may not be extracted.

| Name | URL | Notes |
|------|-----|-------|
| Het Financieele Dagblad | https://news.google.com/rss/search?q=site:fd.nl+(defensie+OR+krijgsmacht+OR+%22Koninklijke+Marine%22+OR+landmacht+OR+luchtmacht+OR+mariniers+OR+NAVO+OR+defensie-industrie+OR+drone+OR+drones)+when:7d&hl=nl&gl=NL&ceid=NL:nl | Defence industry and budgets; paywall |

## Europe, EU and NATO

| Name | URL | Notes |
|------|-----|-------|
| Defence Industry Europe | https://defence-industry.eu/feed/ | European industry, contracts, consortia |
| EDR Magazine | https://www.edrmagazine.eu/feed | European defence review |
| European Security & Defence | https://euro-sd.com/feed/ | European defence policy and industry |
| Hartpunkt | https://www.hartpunkt.de/feed/ | German defence market (German language) |
| Defence24 | https://defence24.com/_rss | Poland and Central/Eastern Europe |
| UK Defence Journal | https://ukdefencejournal.org.uk/feed/ | UK programmes and industry |
| Naval News | https://www.navalnews.com/feed/ | Naval programmes and industry, incl. unmanned systems |
| EU defence industry (DG DEFIS) | https://news.google.com/rss/search?q=site:defence-industry-space.ec.europa.eu+when:7d&hl=en-US&gl=US&ceid=US:en | European Commission defence news, EDF results |
| NATO and EDA | https://news.google.com/rss/search?q=(site:nato.int+OR+site:eda.europa.eu)+when:7d&hl=en-US&gl=US&ceid=US:en | Neither site has a working RSS feed |
| Google News: EU defence funding | https://news.google.com/rss/search?q=(%22European+Defence+Fund%22+OR+EDIP+OR+%22NATO+DIANA%22+OR+%22NATO+Innovation+Fund%22)+when:7d&hl=en-US&gl=US&ceid=US:en | Funding instruments and calls |

## Ukraine

| Name | URL | Notes |
|------|-----|-------|
| Militarnyi | https://news.google.com/rss/search?q=site:militarnyi.com/en+when:7d&hl=en-US&gl=US&ceid=US:en | Ukrainian military news (English); own feed is empty |
| Defense Express | https://news.google.com/rss/search?q=site:en.defence-ua.com+when:7d&hl=en-US&gl=US&ceid=US:en | Ukrainian defence-tech news (English) |

## International trade press

| Name | URL | Notes |
|------|-----|-------|
| Breaking Defense | https://breakingdefense.com/feed/ | Broad coverage, has a Europe desk |
| Defense News | https://www.defensenews.com/feed/ | Broad, international |
| C4ISRNET | https://www.c4isrnet.com/feed/ | C4ISR, sensors, electronic warfare, unmanned systems |
| DefenseScoop | https://defensescoop.com/feed/ | US DoD tech, AI and autonomy; trend-setting programmes |
| The War Zone | https://www.twz.com/feed | Weapons, air defence, drones and unmanned vessels |
