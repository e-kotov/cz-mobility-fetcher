# Data terms

The data this tool retrieves is **not** covered by the licence on this repository.
The MIT licence in `LICENSE` applies to the code only.

## Provider

**Česká republika – Ministerstvo vnitra** (Czech Republic – Ministry of the Interior),
published at <https://www.kamdojizdime.cz/portal-geolokacnich-dat>.

Contact for licensing questions: **osr@mvcr.cz**

## Podmínky stahování (original Czech text)

> Poskytovatelem dat je Česká republika - Ministerstvo vnitra.
>
> Stažením dat nenabývá uživatel vlastnických práv k datům.
>
> Jakékoli nakládání s daty je možné pouze se souhlasem Ministerstva vnitra.
>
> Uživatel je povinen při jakémkoli užití dat či jejich části uvádět Poskytovatele jako
> zdroj dat. Nesmí tím však vzniknout dojem, že Poskytovat podporuje uživatele dat či
> způsob, jak data využívá.
>
> Data ani jejich část nesmí být užity ke komerčním účelům.
>
> Údaje nesmí být uživatelem jakkoli měněny či modifikovány.
>
> Ministerstvo vnitra se zříká odpovědnosti za případné škody způsobené v důsledku
> používání dat uživatelem.
>
> Objem stahovaných dat je omezen. V případě potřeby stažení většího objemu dat, budete
> vyzváni k uzavření bezplatné licenční smlouvy o poskytnutí dat.
>
> Pro bližší informace k podmínkám užívání dat či k uzavření licenční smlouvy kontaktujte
> osr@mvcr.cz.

## Working translation

This translation is provided for convenience only. The Czech text above governs.

- The data provider is the Czech Republic – Ministry of the Interior.
- Downloading the data grants you no ownership rights to it.
- Any handling of the data is possible only with the consent of the Ministry of the Interior.
- You must credit the provider as the source of the data in any use of the data or any part
  of it. This must not create the impression that the provider endorses you or the way you
  use the data.
- Neither the data nor any part of it may be used for commercial purposes.
- The values must not be altered or modified in any way.
- The Ministry of the Interior disclaims liability for any damage caused by your use of the
  data.
- **The volume of downloaded data is limited.** If you need to download a larger volume,
  you will be asked to conclude a free licence agreement.
- For details on the terms of use or to conclude a licence agreement, contact osr@mvcr.cz.

## What this means in practice for this tool

**Contact osr@mvcr.cz before a full harvest.** A complete run is 25,032 requests covering
every municipality and period. That is unambiguously the "larger volume" case the terms
describe. Use `--dry-run`, `--limit-municipalities` or `--municipalities` to work with a
small subset while you are still developing, and arrange the licence agreement before you
scale up.

**This repository ships no data.** `data/` is gitignored. Redistributing the retrieved
files — including the derived Parquet outputs — would be "handling the data" and requires
the Ministry's consent. Publish your analysis, not the dataset, unless you have that
consent in writing.

**The tool never modifies values.** It parses, renames columns and writes Parquet, but it
does not round, impute, rescale, redistribute or interpolate anything. Suppressed cells stay
missing rather than becoming zero. If you want the original Czech column headers verbatim,
pass `--column-names czech`; `reference/column_crosswalk.csv` makes the English naming fully
reversible either way.

**Attribution.** Cite the Ministry of the Interior as the data source in any output, and do
not imply that the Ministry endorses your work. See the citation block in the README.
