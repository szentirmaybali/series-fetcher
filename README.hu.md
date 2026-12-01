# series-fetcher — magyar leírás

Elég egy címet megadni (akár évadszámmal), vagy egy sorozat-/évadoldal URL-jét.
A szedő megtalálja a hozzá tartozó oldalt, kiszedi az összes epizódot, kideríti
a beágyazott lejátszót (`videa.hu`, `indavideo.hu`), és átadja a letöltést a
saját MeTube-példánynak.

## Telepítés

```bash
git clone https://github.com/szentirmaybali/series-fetcher.git
cd series-fetcher
./install.sh
```

A telepítő létrehozza a mappákat, a `.env`-t a `.env.example` alapján (600 jog),
lehúzza a rögzített image-eket, és elindítja a két konténert. Ha nincs Docker,
a hivatalos telepítővel feltelepíti — a sudo-jelszót te géped be.

UI-k:

- Szedő: <http://localhost:3000/>
- MeTube: <http://localhost:8086/>

Portok módosítása: `.env` → `FETCHER_PORT`, `METUBE_PORT`, majd
`docker compose up -d`.

## Használat

### Cím alapján

1. A **Cím alapján keresés** mezőbe írd be a címet, pl. `Távoli város 99. évad`
   (vagy `Távoli város 99`). Az ékezeteket a szedő maga eltávolítja.
2. Megjelennek a jelöltek — **addig nem történik letöltés, amíg nem kattints
   egyre**. A megfelelő évadoldal és évadszám automatikusan bekerül a mezőkbe.
3. **Epizódok keresése** → előnézet, majd **Küldés a MeTube-nak**.

A címkeresés a `jobbmintatv.pro` saját keresőjét használja. Ha ott nincs találat,
a `videa.hu` egyedi videói között keres tartalékként; ezek egyetlen epizódként
jelennek meg az előnézetben.

### URL alapján

1. Illeszd be a sorozat- vagy évadoldal URL-jét, pl.
   `https://jobbmintatv.pro/online/Tavoli_varos/99_evad/`.
2. Opcionális: évadszám, célmappa, fájlnév-előtag.
3. **Epizódok keresése** → előnézet.
4. Az **Összes kijelölése / Kijelölés megszüntetése** kapcsolóval egy kattintásra
   kijelölhető vagy törölhető a teljes lista.
5. **Küldés a MeTube-nak** → a kijelölt epizódok a sorba kerülnek.

A már kész vagy sorba álló epizódok `SKIPPED` jelzéssel kimaradnak.

## Megjegyzések

- A felderítő mintái az `app.py` elején vannak (`EP_RE`, `SEASON_RE`, `PAGE_RE`,
  `source_info()`). Más oldal támogatásához ezeket kell kiegészíteni.
- A videó hostot a MeTube-ban lévő yt-dlp-nek is támogatnia kell.
- Egyik szolgáltatásnak sincs hitelesítése — csak megbízható LAN-on vagy VPN
  mögött használd, ne tedd ki közvetlenül az internetre.
- Leállítás, adatok megőrzésével: `docker compose down`.

Részletesebb angol leírás: [README.md](README.md).
