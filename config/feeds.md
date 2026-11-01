# Feeds

The pipeline reads every table row below (`| Name | URL | Notes |`). One feed
per row; keep the three columns. The headings and the text outside the tables
are only there for humans.

- **Name**: shown in the front-end and the digest.
- **URL**: the RSS/Atom feed URL. Must be unique.
- **Notes**: free text for humans; ignored by the pipeline.

Removing a row deactivates the feed (its articles are kept).

Google News searches are used for sites without a working RSS feed (`site:`
queries) and for topic searches. Keep `when:7d` in those queries, otherwise
Google returns results that are years old.

## Netherlands

| Name | URL | Notes |
|------|-----|-------|
| Defensie.nl | https://news.google.com/rss/search?q=site:defensie.nl+when:7d&hl=nl&gl=NL&ceid=NL:nl | Dutch MoD news; defensie.nl has no RSS feed |
| Dutch Defence Press | https://feeds.feedburner.com/dutchdefencepress/DDPNL | Dutch defence news site; low volume |
| Google News NL: defensie en drones | https://news.google.com/rss/search?q=defensie+(drones+OR+onbemand+OR+onbemande+OR+autonoom+OR+autonome)+when:7d&hl=nl&gl=NL&ceid=NL:nl | Dutch-language coverage |
| Google News: Netherlands defence and unmanned | https://news.google.com/rss/search?q=(Netherlands+OR+Dutch)+(defence+OR+defense+OR+military)+(drone+OR+unmanned+OR+autonomous)+when:7d&hl=en-US&gl=US&ceid=US:en | English-language coverage of the Netherlands |
| Google News: TNO | https://news.google.com/rss/search?q=TNO+(defence+OR+defense+OR+military+OR+drone)+when:7d&hl=en-US&gl=US&ceid=US:en | TNO itself in the news |

## Europe, EU and NATO

| Name | URL | Notes |
|------|-----|-------|
| Defence Industry Europe | https://defence-industry.eu/feed/ | European industry, contracts, consortia |
| EDR Magazine | https://www.edrmagazine.eu/feed | European defence review |
| European Security & Defence | https://euro-sd.com/feed/ | European defence policy and industry |
| Hartpunkt | https://www.hartpunkt.de/feed/ | German defence market (German language) |
| Defence24 | https://defence24.com/_rss | Poland and Central/Eastern Europe |
| UK Defence Journal | https://ukdefencejournal.org.uk/feed/ | UK programmes and industry |
| Naval News | https://www.navalnews.com/feed/ | USVs, UUVs and naval autonomy |
| EU defence industry (DG DEFIS) | https://news.google.com/rss/search?q=site:defence-industry-space.ec.europa.eu+when:7d&hl=en-US&gl=US&ceid=US:en | European Commission defence news, EDF results |
| NATO and EDA | https://news.google.com/rss/search?q=(site:nato.int+OR+site:eda.europa.eu)+when:7d&hl=en-US&gl=US&ceid=US:en | Neither site has a working RSS feed |
| Google News: EU defence funding | https://news.google.com/rss/search?q=(%22European+Defence+Fund%22+OR+EDIP+OR+%22NATO+DIANA%22+OR+%22NATO+Innovation+Fund%22)+when:7d&hl=en-US&gl=US&ceid=US:en | Funding instruments and calls |

## Ukraine

| Name | URL | Notes |
|------|-----|-------|
| Militarnyi | https://news.google.com/rss/search?q=site:militarnyi.com/en+when:7d&hl=en-US&gl=US&ceid=US:en | Ukrainian military news (English); own feed is empty |
| Defense Express | https://news.google.com/rss/search?q=site:en.defence-ua.com+when:7d&hl=en-US&gl=US&ceid=US:en | Ukrainian defence-tech news (English) |
| Google News: Brave1 and drone coalition | https://news.google.com/rss/search?q=(Brave1+OR+%22drone+coalition%22+OR+(Ukraine+drone+%22joint+production%22))+when:7d&hl=en-US&gl=US&ceid=US:en | Ukrainian innovation and international cooperation |

## International trade press

| Name | URL | Notes |
|------|-----|-------|
| Breaking Defense | https://breakingdefense.com/feed/ | Broad coverage, has a Europe desk |
| Defense News | https://www.defensenews.com/feed/ | Broad, international |
| C4ISRNET | https://www.c4isrnet.com/feed/ | C2, sensors, unmanned systems |
| DefenseScoop | https://defensescoop.com/feed/ | US DoD tech, AI and autonomy; trend-setting programmes |
| The War Zone | https://www.twz.com/feed | Drones, unmanned vessels, weapons tech |

## Topic searches

| Name | URL | Notes |
|------|-----|-------|
| Google News: military drones | https://news.google.com/rss/search?q=(%22military+drone%22+OR+%22loitering+munition%22+OR+%22counter-drone%22)+when:7d&hl=en-US&gl=US&ceid=US:en | Broad catch-all search |
| Google News: unmanned maritime | https://news.google.com/rss/search?q=(%22unmanned+surface+vessel%22+OR+%22unmanned+underwater+vehicle%22)+navy+when:7d&hl=en-US&gl=US&ceid=US:en | Broad catch-all search |
| Google News: autonomy test and evaluation | https://news.google.com/rss/search?q=(autonomous+OR+unmanned)+(%22test+and+evaluation%22+OR+TEVV+OR+certification+OR+swarm)+military+when:7d&hl=en-US&gl=US&ceid=US:en | Matches TNO capabilities: TEVV, swarming |
