# -*- coding: utf-8 -*-
"""Návod k aplikaci (dlaždice „Návod“ v Nástrojích): co aplikace umí a jak se ovládá.

Každé téma je karta, která otevře text v okně (cíl typu ``info``; listuje se šipkami). Texty popisují
to, co je na obrazovkách opravdu vidět – názvy dlaždic a tlačítek jsou stejné jako v aplikaci, a když
se něco přejmenuje, patří to změnit i tady (hlídá to test).
"""

import app_api as api

# (název karty, krátký popis na kartu – nejvýš 24 znaků, víc se na kartu nevejde –, ikona, text)
TOPICS = (
    ("Ovládání", "Ovladač a nabídka karty", "settings", """\
Aplikace se ovládá ovladačem televize: šipkami se vybírá, OK potvrzuje, Zpět vrací o krok. \
Podržením tlačítka Zpět se z kterékoli obrazovky vrátíte rovnou do hlavní nabídky.

Vlevo je sedm sekcí: Oblíbené, Rozkoukané, Stažené, Filmy, Seriály, iVysílání a Nástroje. Nahoře vlevo je lupa (hledání) \
a vedle ní profil, který se právě dívá. Hledat hlasem: v Hledat vyberte tlačítko mikrofonu vedle pole \
a řekněte název. Tlačítko mikrofonu přímo na ovladači si na Google TV bere Asistent Google; \
na ovladačích s tlačítkem Hledat to tlačítko otevře hledání v aplikaci a rovnou poslouchá.

Podržení OK na kartě otevře její nabídku. Podle toho, co je to za kartu, v ní je: Přehrát od začátku, \
Stáhnout na disk, přidat do oblíbených nebo odebrat, Označit jako zhlédnuté, Odebrat z Rozkoukaných \
a Opravit přiřazení.

Štítky na plakátech říkají, kde titul je (Přehraj.to, iVysílání), jestli má český nebo slovenský \
dabing (CZ, SK) a jestli je k mání ve 4K."""),

    ("Hledání", "Filmy, herci, režiséři", "search", """\
Hledání otevřete lupou vlevo nahoře (je na každé obrazovce).

Hledá se najednou ve vašich videích, v iVysílání, na Přehraj.to a (s klíčem TMDB) mezi filmy a seriály. \
Stačí i jméno herce nebo režiséra, klidně jen příjmení: aplikace nabídne osobu a rovnou její \
nejznámější tituly; po otevření osoby její filmy a seriály, které jsou k mání (jdou seřadit). U herce \
jsou to tituly, ve kterých hraje, u režiséra ty, které režíroval; kdo dělá obojí, má na začátku výpisu \
dlaždici Režie nebo Herecké role.

Naposledy hledané výrazy si aplikace pamatuje a nabídne je znovu.

Když film na Přehraj.to pod českým názvem není, zkuste původní název – nebo na stránce titulu \
tlačítko Další → Hledat ručně."""),

    ("Filmy a seriály", "Všechny, žánry, roky", "all", """\
Sekce Filmy a Seriály nabízejí tituly podle databáze TMDB. Potřebují klíč TMDB (je zdarma, zadává se \
v Nastavení).

Každá má pět dlaždic: Všechny (vše, co aplikace na Přehraj.to a v iVysílání našla), Nově přidané \
(co tam přibylo v posledních týdnech), Žánry, Roky a České a slovenské. Pod dlaždicemi jsou řady \
Nově přidané, Právě populární a Mohlo by se vám líbit – doporučení podle toho, co jste sledovali a co \
máte v oblíbených.

Výpisy ukazují jen tituly, které opravdu jsou k mání na Přehraj.to nebo v iVysílání. Aplikace to \
ověřuje na pozadí, proto se nový výpis chvíli plní – řádek dole říká, kolik titulů zbývá ověřit. \
Co se jednou ověří, zůstává.

První karta každého výpisu je Seřadit: podle hodnocení, roku nebo oblíbenosti (u nově přidaných podle \
data přidání). Nejlépe hodnocené nebo nejnovější tituly tak najdete ve výpisu Všechny. Výpis se jen přeskládá, tituly v něm zůstávají tytéž. Na kartě je i počet titulů ve výpisu – \
„zatím“, dokud se ještě ověřuje.

Přehraj.to počet dotazů omezuje. Když jich je moc, ověřování si dá přestávku a pokračuje samo; \
výpis i Diagnostika to napíšou."""),

    ("Stránka filmu a seriálu", "Přehrát, verze, díly", "folder", """\
Po otevření titulu jsou nahoře tlačítka:

Přehrát – pustí nejlepší verzi podle vašich předvoleb; na tlačítku je její jazyk a kvalita a pod \
popisem, o který soubor jde.
Stáhnout na disk – uloží tutéž verzi na disk.
V iVysílání – když je titul i tam.
Upoutávka – přehraje se v aplikaci a po skončení se vrátí sem. Když YouTube video mimo svou aplikaci nedovolí, zkusí se jiná upoutávka téhož titulu; když nejde žádná, aplikace se zeptá, jestli ji otevřít v YouTube.
Více o filmu – celý popis, režie, obsazení.
Do oblíbených – přidá titul do sekce Oblíbené.
Další – Hledat ručně a Jazyk a kvalita u tohoto filmu (nebo seriálu): nastavení jen pro tento titul.

Pod tlačítky je řada „Verze na Přehraj.to“: každá karta je jeden soubor s jazykem, kvalitou, velikostí \
a délkou. Kterou pustíte, tu si aplikace u titulu zapamatuje.

Dál jsou řady s filmovou sérií, podobnými tituly a herci. U seriálu jsou tu řady a díly; první karta \
vede na rozkoukaný nebo první nezhlédnutý díl. Díl se klepnutím rovnou pustí; podržení OK na dílu \
nabídne „Vybrat verzi a kvalitu“ (všechny soubory dílu, i v nižší kvalitě) a „Stáhnout díl na disk“. \
Na konci každé řady je karta „Stáhnout celou řadu“. Když je díl na Přehraj.to jen v nižší kvalitě, \
než máte nastavenou, pustí se i tak a přehrávač to oznámí; stejně je to u filmů. Soubor, který má \
úplně jinou délku, než má díl nebo film mít (ukázka, celá řada v jednom, jiný film stejného jména), \
se pustí, jen když jiný není.

Když se zvolená verze nepodaří přehrát, přehrávač sám zkusí další nejlepší."""),

    ("Přehrávač", "Zvuk, titulky, další díl", "history", """\
OK během přehrávání ukáže ovládání: pauza, posun zpět a vpřed, časová osa. Šipkou nahoru se dostanete \
na tři tlačítka vpravo nahoře: zvuková stopa, titulky a přehrát od začátku.

Zvuk – okno se zvukovými stopami (jazyky, ✓ je ta, která hraje). Pod nimi jsou dva řádky:

Výstup zvuku – co se stane s prostorovým zvukem: předat soundbaru, nechat dekódovat aplikaci, \
totéž s tlumenými basy, nebo stereo. Když film hučí nebo duní, zkuste „Prostorový s tlumenými basy“.

Posun zvuku – když zvuk nesedí na ústa. Posouvá se po 25 ms a změna platí hned.

Noční režim – hlasité scény tišeji, tiché hlasitěji a řeč výrazněji, ať se v noci nemusí pořád \
sahat na hlasitost. Zapíná se a vypíná klepnutím a platí pro všechna videa, dokud ho nevypnete.

Titulky – výběr nebo vypnutí; „Velikost a pozadí“ mění jejich vzhled. Tlačítko je u každého videa \
z Přehraj.to, i když video vlastní titulky nemá. „Najít titulky (OpenSubtitles)“ \
najde české a slovenské titulky na OpenSubtitles.com a hned je zapne; příště se přidají samy. Potřebuje \
v Nastavení klíč k rozhraní OpenSubtitles (zdarma po registraci na opensubtitles.com), jméno a heslo \
zvýší počet stažení za den.

Jiný obsah? – když ve videu hraje něco úplně jiného než vybraný film nebo díl. Aplikace si tu verzi \
zapamatuje, k tomuto titulu ji už nenabídne a hned pustí jinou verzi. Když žádná jiná není, film \
zmizí ze seznamů dostupných titulů. Omyl jde vzít zpět na stránce titulu („Vrátit vyřazené verze“).

Co zvolíte u jednoho dílu, platí pro celý seriál.

Rozkoukané video se zeptá, jestli navázat, nebo začít znovu. U dílu seriálu je s ovládáním vpravo \
dole tlačítko „Další díl“: pustí další díl hned (tento se počítá jako zhlédnutý). Při závěrečných \
titulcích se další díl nabídne sám a po deseti sekundách se pustí; přechodem na Zavřít odpočet \
zastavíte a díváte se dál.

Znělka seriálu – na začátku dílu je s ovládáním vpravo dole tlačítko „Označit znělku“. Stiskněte ho, \
když znělka začíná, přetočte na její konec a stiskněte „Znělka končí tady“. Aplikace si znělku \
zapamatuje pro celý seriál: u dalších dílů se tlačítko „Přeskočit znělku“ samo nabídne, jakmile \
znělka začne, a stačí stisknout OK. Když díl začíná úvodní scénou, vyvolejte ovládání a tlačítko \
stiskněte, až znělka začne – skočí o její délku dál. Podržení tlačítka znělku zapomene (když nesedí). \
Aplikace znělku sama nepoznává, pamatuje si jen to, co označíte."""),

    ("Jazyk a kvalita", "Dabing, titulky, 4K", "settings:movies", """\
Dlaždice „Jazyk a kvalita přehrávání“ v Nástrojích nastavuje pro celou aplikaci tři věci:

Jazyk – Český nebo slovenský dabing, Originál s titulky, nebo Je mi to jedno. Podle toho se vybírá \
verze a řadí výpisy.

Kvalita – Nejvyšší dostupná, 1080p, 720p, nebo Úsporná (nejmenší soubor).

Nejnižší kvalita – co se vůbec nabízí: Bez omezení, HD a vyšší, Jen Full HD a vyšší, Jen 4K. \
Titul, který je jen v horší kvalitě, ve výpisech zůstane se štítkem „nižší kvalita“ (řadí se až \
za ostatní) a pustí se nejlepší verze, která je. Platí pro všechny profily, protože \
seznam dostupných titulů je společný; jazyk a kvalita jsou u každého profilu vlastní.

Jen pro jeden titul: na jeho stránce tlačítko Další → „Jazyk a kvalita u tohoto filmu“ (u seriálu \
platí pro všechny díly). Tytéž tři věci se uloží jen k tomuto titulu; zbytek aplikace se dál řídí \
Nástroji. Tlačítko Další pak nese poznámku „vlastní nastavení“ a volba „Podle nastavení aplikace“ \
vrátí titul zpět.

Přehraj.to ve výpisu označuje soubory jen slovem „HD“, ať jde o 720p nebo 4K. Skutečnou kvalitu \
aplikace pozná až ze stránky videa nebo při přehrání, a pak ji ukazuje přesně."""),

    ("Oblíbené a Rozkoukané", "Co sledujete", "favorites", """\
Oblíbené: titul přidáte tlačítkem „Do oblíbených“ na jeho stránce, nebo podržením OK na kartě. \
Oblíbený film se klepnutím rovnou pustí; oblíbený seriál otevře přehled všech řad a dílů. \
Film, který na Přehraj.to zatím není v jazyce a kvalitě, jakou chcete, aplikace hlídá a dá vědět, \
až se objeví. U oblíbeného seriálu dá vědět, když vyjde nový díl a je na Přehraj.to; seriál, který \
sledujete, se s ním vrátí do Rozkoukaných.

Rozkoukané: všechno, co jste nedokoukali, s ukazatelem, kde jste skončili. Nahoře je velký panel \
s tím posledním. Klepnutí na kartu pustí film nebo díl rovnou od místa, kde jste skončili; od začátku \
ho pustíte podržením OK → Přehrát od začátku. Každý seriál tu má jednu kartu se svým plakátem, \
dokud nedokoukáte poslední díl poslední řady: klepnutí pokračuje rozkoukaným dílem, jinak pustí \
další díl v pořadí.

Odebrat z Rozkoukaných: podržte OK na kartě a zvolte „Odebrat z Rozkoukaných“. Stejně jde video \
označit jako zhlédnuté nebo nezhlédnuté.

Rozkoukané se ukazuje i na domovské obrazovce televize v řadě „Pokračovat ve sledování“."""),

    ("Stahování na disk", "Hraje i bez internetu", "download", """\
Na stránce titulu je tlačítko „Stáhnout na disk“; u karty je totéž v nabídce (podržení OK). \
U seriálu jde stáhnout jednotlivý díl (podržení OK na dílu → „Stáhnout díl na disk“) i celá řada \
najednou (karta „Stáhnout celou řadu“ na konci řady).

Sekce Stažené v postranní nabídce je rozdělená podle toho, co se staženým uděláte:
Stahuje se – co se právě stahuje nebo čeká ve frontě.
Filmy k zhlédnutí – stažené filmy, které jste ještě neviděli, rozkoukané napřed. Karta „Všechny \
stažené filmy“ na konci řady ukáže i zhlédnuté; tam je dlaždice Seřadit (podle názvu, roku, \
hodnocení nebo velikosti) a volba se pamatuje.
Seriály – jedna karta na seriál. Klepnutí pustí díl, kterým pokračujete; podržení OK nabídne \
všechny stažené díly a smazání zhlédnutých nebo všech dílů seriálu.
Zhlédnuté – můžete smazat – co už jste viděli; první karta smaže všechno zhlédnuté najednou a ukáže, \
kolik místa se uvolní.
Úložiště – „Kam stahovat“ (výběr disku, s tím, kolik stažené zabírají a kolik je volno) a „Přesunout \
vše na jiný disk“.

Stažený soubor má při přehrání přednost: hraje z disku, hned a bez internetu.

V Nastavení jde zapnout „Mazat stažené po dokoukání“.

„Stahovat další díly seriálu dopředu“ (v Nastavení: Vypnuto, Jeden díl, Dva díly) – když díl seriálu \
pustíte ze staženého souboru, aplikace sama stáhne další díl (nebo dva), ať je připravený. Díl, který \
si takto stáhla sama, po dokoukání smaže; díly stažené ručně nechává. Když na disku nezbývá dost \
místa nebo díl na Přehraj.to není, nic se nestahuje.

Disk naformátovaný jako FAT32 neuloží soubor větší než 4 GB – pro filmy ve vysoké kvalitě je lepší exFAT."""),

    ("iVysílání ČT", "Živě a pořady ČT", "history", """\
Sekce iVysílání nepotřebuje přihlášení. Nabízí živé vysílání s programem a kategorie pořadů; \
v pořadu jsou řady a díly.

Na konci výpisu pořadu je karta „Přidat do oblíbených“: pořad se pak objeví v „Moje pořady“ \
i s počtem nových dílů. Rozkoukané díly jsou v sekci Rozkoukané spolu s ostatními a po dokoukání \
se nabídne další díl.

Některé pořady (hlavně zahraniční) ČT chrání tak, že je tahle aplikace přehrát nesmí. Ty se otevřou \
v oficiální aplikaci iVysílání, pokud ji v televizi máte."""),

    ("Účet Přehraj.to a vaše videa", "Přihlášení a vaše videa", "login", """\
E-mail a heslo k Přehraj.to se zadávají v Nástrojích → Nastavení a přihlášení. S účtem se filmy \
přehrávají v původní kvalitě; bez něj jen v převedených verzích.

Nová videa z účtu si aplikace načítá sama po otevření. „Synchronizovat s účtem“ (tamtéž v Nastavení) \
projde účet celý: přidá, co chybí, odebere, co jste z účtu smazali, a doplní hodnocení a plakáty i tam, \
kde se to dřív nepovedlo.

Když aplikace soubor přiřadí ke špatnému filmu nebo dílu, podržte OK na kartě a zvolte \
„Opravit přiřazení“.

Klíč TMDB (zdarma na themoviedb.org) se zadává tamtéž. Bez něj nefungují sekce Filmy a Seriály."""),

    ("Profily", "Každý má své", "favorites:history", """\
Každý profil má vlastní Rozkoukané, Oblíbené, Moje pořady z iVysílání, předvolby jazyka a kvality \
a naposledy hledané výrazy. Katalog, seznam dostupných titulů (i nejnižší kvalita, podle které se \
sestavuje), stažené soubory a přihlášení jsou společné.

Profil přepnete kliknutím na jeho jméno nahoře na hlavní obrazovce, nebo dlaždicí Profil \
v Nástrojích. Tamtéž se přidává nový: vyberete obrázek a napíšete jméno.

Když je profilů víc, aplikace se po spuštění zeptá, kdo se dívá."""),

    ("Záloha, aktualizace, potíže", "Když něco nefunguje", "sync", """\
Záloha a obnova (Nástroje): uloží katalog, historii, oblíbené, profily, nastavení a seznam \
dostupných titulů do jednoho souboru na disk a umí je vrátit. Heslo k Přehraj.to v záloze není. \
Aby záloha přežila odinstalaci aplikace, zvolte v okně zálohy „Povolit zálohu, která přežije odinstalaci“.

Smazat historii (Nástroje): po potvrzení smaže hledané výrazy a historii přehrávání tohoto profilu \
(Rozkoukané, Naposledy přehrané, značky zhlédnuto, nabízené další díly, iVysílání). Katalog, oblíbené, \
stažená videa a nastavení zůstanou.

Aktualizace: aplikace se na novou verzi zeptá sama po spuštění. Ručně: Nastavení a přihlášení → \
Zkontrolovat aktualizace.

Diagnostika (Nástroje) ukazuje stav účtu, připojení a poslední chyby. Má tři tlačítka:
Zkontrolovat znovu.
Zkouška Přehraj.to – ověří, jestli hledání na Přehraj.to vrací to, co má.
Hlášení – ukáže kód QR. Namiřte na něj fotoaparát telefonu a klepněte na „Napsat e-mail“: otevře \
se nový e-mail s textem hlášení (adresát je e-mail vašeho účtu Přehraj.to), který můžete odeslat, \
přeposlat tomu, kdo aplikaci spravuje, nebo zkopírovat.

Když film nejde přehrát: zkuste jinou verzi z řady „Verze na Přehraj.to“. Když zvuk hučí nebo nesedí \
na ústa: v přehrávači tlačítko Zvuk → Výstup zvuku nebo Posun zvuku. Když výpis hlásí, že Přehraj.to omezuje dotazy: \
stačí počkat, aplikace pokračuje sama."""),
)


def guide(params):
    """Výpis témat návodu: karta = téma, po otevření text v okně."""
    cards = []
    for title, subtitle, icon, text in TOPICS:
        card = api._card(title, {"type": "info", "call": "", "title": title, "params": {"text": text}},
                         subtitle, icon=icon)
        cards.append(card)
    return {"items": cards, "next": None, "title": "Návod"}


def tile():
    """Dlaždice do Nástrojů."""
    return api._card("Návod", api._target("list", "guide", {}, "Návod"), "Co aplikace umí a jak ji ovládat",
                     icon="help")


ACTIONS = {"guide": guide}
