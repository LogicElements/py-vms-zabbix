# Plán – zabbixvms

## Typ výstupu

- zdrojový kód – balíček `zabbixvms` se službou a tray aplikací
- testy – `pytest`
- konfigurace – šablona pro Zabbix ve formátu YAML
- dokumentace – návod k nastavení Zabbixu

## Prostředí a nástroje

- Python 3.12 a novější, pouze Windows
- setuptools, zdroje v `src/`, struktura modulů podle [návrhu](NAVRH-zabbixvms.md)
- závislosti: `mysql-connector-python`, `jsonpickle`, `zabbix_utils`, `pywin32`, `PyYAML`
- čtení z Eaton IPP přes `urllib` ze standardní knihovny, bez další závislosti
- testy: `pytest`; výpočty a konfigurace proti podvrženým objektům, databázové dotazy proti testovací databázi `BVMS`
- služba a ikona v systray se ověřují ručně (`sc.exe query`, restart serveru, pohled na ikonu)

## Etapy

| # | Název | Hotovo |
| --- | --- | --- |
| 1 | Kostra balíčku a konfigurace | [x] |
| 2 | Katalog metrik a sběr z databáze | [x] |
| 3 | Odesílání a smyčka agenta | [x] |
| 4 | Služba Windows | [x] |
| 5 | Tray aplikace | [x] |
| 6 | Logování a vlastní stav agenta | [x] |
| 7 | Šablona pro Zabbix a návod | [x] |
| 8 | Sledování surových dat | [x] |
| 9 | Doplňování konfigurace | [x] |
| 10 | Aktuální statistiky z information_schema | [x] |
| 11 | Připojení bez otevřené transakce | [x] |
| 12 | Nová tabulka surových dat bez zápisu | [x] |
| 13 | Sledování UPS serveru | [x] |
| 14 | Stav agenta jen na hostu serveru | [x] |
| 15 | Sledování trendových dat | [x] |
| 16 | UPS ze `status.json` IPP 2.0 | [x] |
| 17 | Opakované čtení zamčeného `status.json` | [x] |
| 18 | Přítomnost napájecího napětí UPS | [x] |


### Etapa 1 – Kostra balíčku a konfigurace
**Účel:** Založit strukturu balíčku a zprovoznit konfiguraci v `ProgramData`.
**Řeší:** UC1-R1, UC2-R1, UC2-R3, UC2-R4, UC2-R6, UC2-R7
**Kroky:**
1. Přejmenovat `src/zabagent` na `src/zabbixvms` a odstranit moduly `ZabAgent.py`, `ZabConfig.py`, `ZabSender.py`.
2. Upravit v `pyproject.toml` `package-data` na `zabbixvms` a doplnit `data/*.yaml`; přidat `pytest` jako vývojovou závislost.
3. Vytvořit `service.py` a `tray.py` s prázdnou funkcí `main()` a deklarovat vstupní body `zabbixvms-service` a `zabbixvms-tray`.
4. Vytvořit `config.py` s třídami `Config`, `ZabbixConfig`, `DatabaseConfig` a `Turbine`.
5. Implementovat uložení a načtení konfigurace přes `jsonpickle`.
6. Implementovat cestu `C:\ProgramData\LogicElements\ZabbixVms\config.json` a nasazení výchozí konfigurace z `data/config_default.json`, pokud soubor ještě neexistuje.
7. Implementovat kontrolu rozsahů: 1 až 4 turbíny, 0 až 2 buffery u turbíny.
8. Napsat testy: uložení a načtení konfigurace se shodnými hodnotami, nasazení výchozí konfigurace do prázdné složky, ponechání existujícího souboru beze změny, odmítnutí konfigurace mimo povolené rozsahy.

**Poznámka k dokončení:** UC2-R6 přešel na Hotovo až v etapě 2, kdy se z nastavené databáze
opravdu čte. UC2-R4 zůstává ve stavu Zbývá – jeho kód je hotový (agent konfiguraci
nepřepisuje), ale DoD se ověří až proti běžící službě v etapě 4.

### Etapa 2 – Katalog metrik a sběr z databáze
**Účel:** Definovat sadu metrik a naplnit ji hodnotami z databáze `BVMS`.
**Řeší:** UC3-R1, UC3-R2, UC3-R3, UC4-R1, UC4-R2, UC4-R3, UC4-R4, UC4-R5
**Kroky:**
1. Vytvořit `metrics.py` s třídou `Metric`, výčtem `ValueType` a katalogem `METRICS` podle tabulky metrik v PRS.
2. Vytvořit `collector.py` s třídou `Collector` a připojením k MySQL přes `mysql-connector-python`.
3. Implementovat dotaz na řádek informační tabulky podle `SystemId` s vyjmenovanými sloupci.
4. Implementovat dotaz na počty řádků bufferových tabulek z `information_schema.TABLES`.
5. Implementovat výpočty hodnot podle tabulky zdrojů v PRS, včetně hodnoty -1 při stáří nad 1825 dní.
6. Implementovat nulové hodnoty metrik u bufferu, který turbína nemá nastavený.
7. Napsat testy proti podvrženým objektům: výpočet otáček, výpočet stáří, mez -1, nuly u nenastaveného bufferu, shoda odeslaných klíčů s katalogem `METRICS`.
8. Napsat testy proti testovací databázi: přečtení řádku podle `SystemId`, přečtení počtů řádků bufferů, nezávislost hodnot na pořadí sloupců informační tabulky.

**Poznámka k dokončení:** databázové testy jsou označené značkou `db` a když databáze `BVMS`
není dostupná, přeskočí se (`pytest -m db` je spustí samostatně). Metriky `vms.agent_status`
a `vms.agent_error` collector neplní, pocházejí z vlastního stavu agenta (etapa 6).

### Etapa 3 – Odesílání a smyčka agenta
**Účel:** Odeslat spočítané hodnoty do Zabbixu a rozběhnout opakovaný cyklus.
**Řeší:** UC1-R4, UC2-R2, UC2-R5, UC4-R6
**Kroky:**
1. Vytvořit `sender.py` s třídou `TrapperSender` nad knihovnou `zabbix_utils`.
2. Skládat název hostu jako `<location>_<název turbíny>`.
3. Vyhodnotit `failed` v odpovědi trapperu a odmítnuté hodnoty ohlásit jako chybu.
4. Vytvořit `agent.py` s třídou `Agent`: cyklus přes turbíny z konfigurace, odeslání hodnot, prodleva 5 sekund.
5. Ošetřit výjimky jednoho cyklu tak, aby smyčka pokračovala dalším cyklem.
6. Napsat testy proti podvrženým objektům: složení názvu hostu, odeslání na adresu a port z konfigurace, pokračování smyčky po výjimce v cyklu, prodleva mezi cykly.

**Doplněno po dokončení etapy:** prodleva mezi cykly se nastavuje v konfiguraci
(`ZabbixConfig.period`, 5 až 120 sekund, výchozí 5), takže UC4-R6 i UC2-R2 mají upravené DoD.
Pozor na `jsonpickle`: ten při načtení nevolá `__init__`, takže konfiguraci zapsané starší
verzí agenta nové pole prostě chybí a její čtení by skončilo `AttributeError`. Řeší to
`Config.fill_missing()`, které chybějícím polím doplní výchozí hodnoty – stejným způsobem se
přidají i pole příští.

**Poznámka k dokončení:** UC1-R4 zůstává ve stavu Zbývá – smyčka chybu cyklu přežije a je to
otestované, ale DoD mluví o stavu služby RUNNING, což jde ověřit až v etapě 4. Po chybě cyklu
se zahodí databázové spojení, takže další cyklus navazuje na čerstvé. Odeslání na živý Zabbix
se neověřovalo, aby do něj nešla testovací data.

### Etapa 4 – Služba Windows
**Účel:** Zaregistrovat agenta jako službu, která startuje se systémem a jde ovládat i bez práv administrátora.
**Řeší:** UC1-R2, UC1-R3, UC1-R4, UC1-R7, UC2-R4
**Kroky:**
1. Implementovat v `service.py` třídu `ZabbixVmsService` nad `win32serviceutil.ServiceFramework` s názvem `ZabbixVms`, zobrazovaným názvem „VMS zabbix agent" a popisem služby.
2. Načíst v `SvcDoRun` konfiguraci přes `load_config()` a spustit `Agent.run()`; v `SvcStop` zavolat `Agent.stop()` a ohlásit SCM zastavení.
3. Rozšířit `main()` o příkazy pro registraci a odregistraci služby přes `win32serviceutil.HandleCommandLine`.
4. Nastavit při registraci typ spuštění na Automatic.
5. Nastavit při registraci deskriptor zabezpečení služby tak, aby uživatelé bez práv administrátora směli službu dotazovat, spouštět a zastavovat, ne však měnit její konfiguraci ani ji odregistrovat.
6. Napsat testy proti podvrženému agentovi: `SvcDoRun` spustí smyčku, `SvcStop` ji ukončí, sestavení deskriptoru zabezpečení z požadovaných práv.
7. Ručně ověřit: `sc.exe query ZabbixVms` po registraci, start a stop, stav RUNNING po restartu serveru bez přihlášení, ovládání pod účtem bez práv administrátora, běh služby při nedostupné MySQL a konfigurační soubor beze změny po startu a zastavení.

**Stav:** hotovo. Ruční ověření kroku 7 proběhlo, včetně registrace a odebrání služby, takže
UC1-R2, UC1-R3, UC1-R4, UC1-R7 i UC2-R4 přešly na Hotovo.

Dvě věci, na které se při ověřování narazilo a stojí za zapamatování: `sc.exe delete` se ze
správce služeb projeví až po zavření posledního handlu na službu, takže při otevřené konzoli
Služby zůstane služba v mezistavu (`DeleteFlag=1`) a `install` pak selže s chybou 1072. A při
per-user instalaci Pythonu nenastartuje hostitel služby, viz předpoklad níže.

Předpoklad: Python nainstalovaný pro celý stroj, viz [README](../README.md#instalace). Při
instalaci jen pro uživatele služba nenastartuje a `sc.exe start` skončí chybou 1053, protože
hostitel `pythonservice.exe` nenajde `python3XX.dll` na cestě účtu LocalSystem.

Postup ručního ověření, v prostředí s nainstalovaným balíčkem (`pip install .`) a
z příkazové řádky spuštěné jako administrátor. Píše se `sc.exe`, ne `sc` – v PowerShellu
je `sc` alias pro `Set-Content`, takže samotné `sc` správce služeb nespustí:

```
zabbixvms-service install
sc.exe qc ZabbixVms                 # START_TYPE musí být AUTO_START (UC1-R3)
sc.exe sdshow ZabbixVms             # v SDDL přibyl záznam pro BU, tedy BUILTIN\Users (UC1-R7)
sc.exe start ZabbixVms              # -> RUNNING (UC1-R2)
sc.exe stop ZabbixVms               # -> STOPPED
```

Pod účtem **bez** práv administrátora musí `sc.exe query`, `sc.exe start` a `sc.exe stop` projít,
zatímco `sc.exe config ZabbixVms start= disabled` a `sc.exe delete ZabbixVms` musí selhat na
odepřený přístup (UC1-R7). Pro UC1-R3 restartovat server a bez přihlášení ověřit
`sc.exe query ZabbixVms`. Pro UC1-R4 zastavit MySQL a zkontrolovat, že služba zůstává
RUNNING a po nastartování MySQL zase odesílá. Pro UC2-R4 porovnat otisk konfigurace
před startem a po zastavení:

```
Get-FileHash C:\ProgramData\LogicElements\ZabbixVms\config.json
```

Úklid po ověření: `zabbixvms-service remove`.

### Etapa 5 – Tray aplikace
**Účel:** Zobrazit stav služby ikonou v systray a umožnit z ní službu ovládat a otevřít datovou složku.
**Řeší:** UC1-R5, UC1-R6, UC1-R8, UC2-R8
**Kroky:**
1. Vytvořit `servicecontrol.py` s třídou `ServiceController`: zjištění stavu služby a její spuštění, zastavení a restart přes `win32service`.
2. Implementovat v `tray.py` jednobarevnou ikonu přes `Shell_NotifyIcon` z `win32gui`, s názvem agenta v tooltipu.
3. Odvodit barvu ikony ze stavu služby: jedna barva pro RUNNING, odlišná pro stav, kdy služba neběží.
4. Zjišťovat stav služby s periodou 5 sekund a při jeho změně ikonu překreslit.
5. Sestavit kontextové menu s položkami Spustit, Zastavit, Restartovat a Otevřít datovou složku.
6. Otevřít z položky Otevřít datovou složku adresář `data_folder()`, ve kterém leží konfigurace i log.
7. Zaregistrovat při instalaci automatické spuštění tray aplikace po přihlášení uživatele.
8. Napsat testy proti podvrženým objektům: mapování stavu služby na barvu, volání start, stop a restart z položek menu, cesta otevíraná položkou Otevřít datovou složku.
9. Ručně ověřit: ikona v systray po přihlášení, změna barvy do 5 sekund po `sc.exe stop`, všechny tři akce z menu a otevření datové složky bez výzvy UAC.

**Stav:** kroky 1 až 8 jsou hotové, z kroku 9 prošly barvy ikony a tři akce z menu, takže
UC1-R5 a UC1-R6 jsou Hotovo. UC2-R8 je Hotovo až po opravě práv k složce v `ProgramData` (viz etapa 6) – otevřít
konfiguraci šlo hned, ale uložit ji ne. UC1-R8 se ověřil restartem stroje: po něm běžela
služba i tray aplikace, aniž by je kdokoli spouštěl.

Ikona nese uprostřed písmeno Z, aby nebyla jen barevným čtvercem.

Nad rámec PRS má menu ještě položku Ukončit, protože jinak nešla tray aplikace ukončit
jinak než přes Správce úloh. Ptá se na potvrzení s předvybraným Ne, aby ji omylem
netrefil klik ani Enter.

Podle dohody jsou položky menu česky (Spustit, Zastavit, Restartovat, Otevřít datovou složku),
barvy jsou dvě (zelená běží, červená neběží, a to včetně stavu, kdy služba není nainstalovaná)
a automatické spuštění se zapisuje do `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run`
pod hodnotou `ZabbixVmsTray` při `zabbixvms-service install`; `remove` ji zase smaže.

Postup ručního ověření:

```
zabbixvms-service install
reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run" /v ZabbixVmsTray
zabbixvms-tray                  # nebo se odhlásit a znovu přihlásit (UC1-R8)
sc.exe stop ZabbixVms           # ikona zčervená do 5 s (UC1-R5)
sc.exe start ZabbixVms          # ikona zezelená do 5 s
```

Z kontextového menu ikony vyzkoušet Spustit, Zastavit a Restartovat a výsledek ověřit
příkazem `sc.exe query ZabbixVms` (UC1-R6); položka Otevřít datovou složku musí otevřít
`C:\ProgramData\LogicElements\ZabbixVms` s konfigurací i logem uvnitř a nesmí vyvolat
výzvu UAC (UC2-R8). Pro UC1-R8 restartovat server a po přihlášení
zkontrolovat, že ikona je v systray. Po `zabbixvms-service remove` už hodnota
`ZabbixVmsTray` v registru být nesmí.

### Etapa 6 – Logování a vlastní stav agenta
**Účel:** Zaznamenat chyby do logu a Event Logu a odeslat stav agenta do Zabbixu.
**Řeší:** UC5-R1, UC5-R2, UC5-R3
**Kroky:**
1. Nastavit logování do souboru ve složce `config_path().parent` přes `RotatingFileHandler`, 1 MB na soubor a 5 uchovaných souborů, se záznamem ve tvaru časová značka, úroveň a text.
2. Zapisovat do logu start a zastavení služby, neplatnou konfiguraci, nedostupnost MySQL i Zabbixu a hodnoty odmítnuté Zabbixem.
3. Umožnit zápis do téhož logu službě i tray aplikaci současně.
4. Zapisovat start, zastavení a chyby bránící běhu do Windows Event Logu pod zdrojem `ZabbixVms`.
5. Odvodit v `Agent` stav: 0 po cyklu bez chyby, 1 při varování, po kterém cyklus pokračuje, 2 při chybě bránící získat nebo odeslat hodnoty.
6. Odesílat v každém cyklu `vms.agent_status` a `vms.agent_error` na host každé turbíny, s textem zkráceným na 255 znaků.
7. Napsat testy proti podvrženým objektům: rotace logu po dosažení velikosti, stav 0, 1 a 2 podle průběhu cyklu, prázdný `vms.agent_error` při stavu 0, zkrácení textu na 255 znaků, odeslání obou metrik na každý host.
8. Ručně ověřit záznam startu a zastavení služby v Event Vieweru.

**Stav:** kroky 1 až 7 jsou hotové. Krok 8 proběhl: start i zastavení služby se v Prohlížeči
událostí objevily pod zdrojem `ZabbixVms`, takže UC5-R2 je Hotovo.

**Hotovo, ale se dvěma zádrhely, které stojí za zapamatování:**

- Zápis do jednoho logu ze dvou procesů nestačí ošetřit jen souběžností. Nejdřív se ukázalo,
  že režim append na Windows není atomický (ztratilo se 6 z 60 záznamů), což řeší zámek na
  první bajt souboru. Pak se ukázalo, že tray do logu nesmí vůbec, protože soubor zakládá
  služba pod LocalSystem a `Users` na něm měli jen čtení – `PermissionError` se navíc nikde
  neobjevil, protože tray běží bez konzole. Řeší to `grant_users_data_folder()`, které při
  registraci dá `BUILTIN\Users` na složku v `ProgramData` právo Modify s děděním. Totéž
  odblokovalo ukládání konfigurace (UC2-R8).
- Testy zapisovaly do skutečného Windows Event Logu, než to zachytil `tests/conftest.py`.

Dvě rozhodnutí, která při implementaci padla:

- **Souběžný zápis do jednoho logu.** Otevřít soubor v režimu append nestačí – běhové
  prostředí C ve Windows append emuluje seekem na konec a zápisem, takže si dva procesy
  záznamy přepisují. Ověřeno: ze 60 záznamů se jich ztratilo 6. Každý záznam se proto
  zapisuje pod výhradním zámkem na první bajt souboru (`msvcrt.locking`). Po opravě prošel
  zátěžový test se čtyřmi procesy a 1200 záznamy bez jediné ztráty.
- **Zdroj varování (stav 1).** DoD popisuje stav 1 jako varování, po kterém agent pokračuje,
  ale neříká, co ho vyvolá. Použil se případ, kdy turbína má v konfiguraci bufferovou
  tabulku, která v databázi není: agent počítá dál, ale nula řádků by vypadala jako prázdný
  buffer, což je něco úplně jiného než chybějící tabulka.

Ruční ověření: po `zabbixvms-service install` spustit a zastavit službu a v Prohlížeči
událostí (Windows Logs → Application) najít události zdroje `ZabbixVms`. Log soubor je
v `C:\ProgramData\LogicElements\ZabbixVms\zabbixvms.log`.

### Etapa 7 – Šablona pro Zabbix a návod
**Účel:** Vygenerovat šablonu z katalogu metrik a popsat její nasazení.
**Řeší:** UC3-R4, UC5-R4
**Kroky:**
1. Vytvořit `template.py`, který z katalogu `METRICS` sestaví šablonu ve formátu YAML; každá metrika je položka typu Zabbix trapper s klíčem, názvem, typem hodnoty a jednotkou z katalogu.
2. Doplnit do šablony value map překládající hodnoty 0, 1 a 2 metriky `vms.agent_status` na text.
3. Doplnit do šablony tři triggery: `vms.agent_status` větší než 0, neprázdný `vms.agent_error` s textem chyby ve jméně triggeru, a nedoručení žádné hodnoty po dobu 5 minut.
4. Vygenerovat `src/zabbixvms/data/zabbix_template.yaml` a zahrnout ho do balíčku.
5. Napsat testy: klíče položek šablony odpovídají `METRICS` bez přebytků a bez chybějících, každá položka je typu trapper a má typ hodnoty i jednotku podle katalogu, šablona je platný YAML s value map a třemi triggery.
6. Sepsat `doc/NAVOD-zabbix.md` se třemi kroky: založení hostu `<location>_<název turbíny>`, import šablony z balíčku a přiřazení šablony hostu.
7. Doplnit odkaz na návod do rozcestníku v `README.md`.

**Stav:** hotovo. Šablona se do Zabbixu 7 naimportovala bez ruční úpravy souboru, takže
UC3-R4 i UC5-R4 jsou Hotovo.

Import napoprvé neprošel a stálo to tři kola. Co z toho platí i pro příští úpravy šablony:

- **Triggery nemají v exportu vlastní sekci pod šablonou.** Každý sedí uvnitř položky, na
  kterou se jeho výraz odkazuje (`Invalid tag ... unexpected tag "triggers"`).
- **Uuid musí být verze 4.** Odvozování přes `uuid5`, které drží hodnoty stabilní mezi
  generováními, dává verzi 5 a Zabbix ho odmítne (`Invalid parameter "/1/uuid": UUIDv4 is
  expected`). Řeší se přepsáním bitů verze a varianty, hodnota zůstává deterministická.
- **Sekce skupin se od Zabbixu 6.4 jmenuje `template_groups`**, ne `groups`.

Struktura exportu se z kódu ověřit nedá, rozhodčím je až import na serveru. Testy proto
drží alespoň to, co už víme: tvar uuid, umístění triggerů i název sekce skupin.

**Doplněno po dokončení etapy:** triggery se stejně jako metriky vedou jako tabulka v PRS
a katalog `TRIGGERS` v `metrics.py` je jejím zrcadlem; test tabulku z PRS parsuje a porovnává,
takže se nemohou rozejít. Přidání dalšího triggeru je tak řádek v tabulce, řádek v katalogu
a reimport šablony, bez zásahu do generátoru. Sloupec s klíčem metriky zároveň určuje, pod
kterou položkou trigger v exportu leží.

Export je ve formátu **Zabbix 7.0**, tedy ve verzi serveru, do kterého se importuje. Na jiný
formát se přejde změnou `EXPORT_VERSION` v `template.py` a přegenerováním souboru; pozor, že
samotná verze nestačí – Zabbix v 6.4 přejmenoval sekci `groups` na `template_groups`, což
řeší `groups_section()`. Uuid objektů se odvozují z pevného jmenného prostoru, takže jsou při
každém generování stejné a opakovaný import šablonu aktualizuje místo zakládání druhé.

Ověření: naimportovat `src/zabbixvms/data/zabbix_template.yaml` podle
[návodu](NAVOD-zabbix.md) a zkontrolovat, že u hosta vzniklo dvanáct položek typu Zabbix
trapper, value map u `vms.agent_status` a tři triggery.

### Etapa 8 – Sledování surových dat
**Účel:** Hlásit do Zabbixu, že se surová data VMS a TVMS přestala zapisovat nebo exportovat.
**Řeší:** UC6-R1, UC6-R2, UC6-R3, UC6-R4
**Kroky:**
1. Přidat do `Turbine` pole `raw_prefixes` (výchozí prázdný seznam), v `Turbine.validate()` odmítnout prefix mimo `[A-Za-z0-9_]+` a v `Config.fill_missing()` doplnit prázdný seznam turbínám z konfigurace bez tohoto pole.
2. Doplnit `"raw_prefixes": []` do `data/config_default.json`.
3. Implementovat v `collector.py` přiřazení tabulky k prefixu podle celého názvu `<prefix>_yyyymmdd` nebo `<prefix>_yyyymmddHHMMSS` s platným datem.
4. Implementovat dotaz na `TABLE_NAME` a `UPDATE_TIME` z `information_schema.TABLES` s escapovaným vzorem LIKE pro všechny prefixy turbíny jedním dotazem; turbína bez prefixů se neptá.
5. Implementovat výpočet `vms.raw_tables` (největší počet tabulek jednoho prefixu) a `vms.raw_write_age` (největší stáří `UPDATE_TIME` nejnovější tabulky prefixu, bez tabulky nebo bez `UPDATE_TIME` jeden měsíc), u turbíny bez prefixů 0.
6. Přidat obě metriky a oba triggery z PRS do katalogů v `metrics.py` a přegenerovat `data/zabbix_template.yaml`.
7. Napsat testy konfigurace: výchozí prázdný seznam, uložení a načtení, načtení konfigurace bez pole, odmítnutí neplatného prefixu, pole ve výchozí konfiguraci.
8. Napsat testy collectoru proti podvrženým objektům: přiřazení tabulek včetně prefixů, které jiným jen začínají, a neplatných dat, maximum počtu přes prefixy, stáří zápisu z nejnovější tabulky a nejhoršího prefixu, jeden měsíc bez tabulky a bez `UPDATE_TIME`, nuly a žádný dotaz bez prefixů, escapování vzoru a nastavená databáze.
9. Napsat test proti testovací databázi: prefix, který v databázi není, vrátí prázdný seznam.
10. Upravit test závislostí triggerů na klidu turbíny o `vms.raw_write_age`.
11. Doplnit dokumentaci: `NAVRH-zabbixvms.md`, `NAVOD-zabbix.md` (nastavení prefixů, závislost na klidu), `CHYBY-agenta.md` a úvod `README.md`.
12. Zvýšit verzi balíčku na 0.2.0.
13. Ručně ověřit import šablony do Zabbixu: dvě nové položky, dva triggery a závislost triggeru na zápis na triggeru Turbína pod nominálními otáčkami.

**Stav:** hotovo. Testy prošly včetně databázových proti lokální `BVMS` (MySQL 5.7.17),
takže UC6-R1 až UC6-R4 jsou Hotovo. Ruční krok 13 prošel: šablona se do Zabbixu
naimportovala a trigger na zápis surových dat je závislý na triggeru Turbína pod
nominálními otáčkami. Šablona přibrala jen nové položky a triggery, stávající objekty
i jejich uuid se nezměnily.

Proti skutečným tabulkám surových dat se agent ověřil na serveru s VMS i TVMS (turbíny TG11
a TG12, každá s prefixem `btt_tgXY` a `tgXY_out`). Do Zabbixu tam chodí `vms.raw_tables` = 1
a `vms.raw_write_age` = 1 s, tedy jedna tabulka na prefix a průběžný zápis.

Co stojí za zapamatování: `python -m zabbixvms.template` zapisuje šablonu vedle toho balíčku,
který Python importuje. Ve `.venv` s běžnou (ne editovatelnou) instalací je to kopie
v `site-packages`, ne soubor v `src`, takže se přegenerovává s `PYTHONPATH=src`. Hlídá to test
`test_the_file_in_the_package_is_what_the_generator_builds`, který selže, když zůstane
soubor v `src` starý.

### Etapa 9 – Doplňování konfigurace
**Účel:** Doplňovat do konfigurace jen položky z novějších verzí a při aktualizaci je zapsat do souboru.
**Řeší:** UC2-R7, UC2-R9, UC2-R10
**Kroky:**
1. Nahradit podmínky v `Config.fill_missing()` tabulkou `ADDED_FIELDS` v `config.py` s poli přidanými po první verzi (`ZabbixConfig.period`, `Turbine.raw_prefixes`) a jejich výchozími hodnotami; `fill_missing()` vrací seznam doplněných položek.
2. Při načtení konfigurace odmítnout soubor, ve kterém chybí jiná položka než z `ADDED_FIELDS`, s `ConfigError`, který chybějící položky vyjmenuje.
3. Přidat do `config.py` funkci `complete_config()`: načte konfiguraci bez doplnění, doplní položky z `ADDED_FIELDS`, ověří platnost, uloží zálohu `config.json.bak` a nový soubor zapíše přes dočasný soubor; když nic nechybí nebo soubor neexistuje, nic nezmění.
4. Přidat do `zabbixvms-service` příkaz `complete-config`, který zavolá `complete_config()`, vypíše doplněné položky a u neplatné konfigurace skončí nenulovým kódem.
5. Volat v `install.ps1` po výměně balíčku a před spuštěním služby `zabbixvms-service complete-config`, pokud konfigurace existuje; neúspěch jen ohlásit.
6. Napsat testy: odmítnutí konfigurace bez `system_id`, `location` a celé skupiny, seznam doplněných položek, zápis chybějících položek se zachováním ostatních hodnot, záloha s původním obsahem, beze změny u úplné, chybějící a neplatné konfigurace, příkaz `complete-config` a jeho návratový kód.
7. Doplnit dokumentaci: `README.md`, `BUILD-balicku.md` (aktualizace), `CHYBY-agenta.md` (chybějící položka), `NAVRH-zabbixvms.md`.
8. Zvýšit verzi balíčku na 0.2.1.
9. Ručně ověřit aktualizaci přes `install.ps1` na stroji s konfigurací starší verze: nové položky v `config.json`, záloha `config.json.bak`, služba běží.

**Stav:** kroky 1 až 8 jsou hotové a testy prošly, takže UC2-R9 je Hotovo. UC2-R7 měl
upřesněné DoD o výjimku pro instalační skript, a protože se tím jeho stávající testy
nezměnily, je zase Hotovo. Ruční krok 9 prošel: aktualizace přes `install.ps1` doplnila
do konfigurace starší verze nová pole a nechala vedle `config.json.bak`, takže UC2-R10 je
Hotovo. Python část drží testy, samotný `install.ps1` jen to ruční ověření.
Příkaz `complete-config` se vyzkoušel na souboru ve tvaru z verze 0.1.x v dočasné
složce: doplnil `period` a oba `raw_prefixes` a druhý běh už nic nezměnil.

Chyba při čtení poškozeného souboru dřív prošla ven jako výjimka jsonpickle. Knihovna
zkouší postupně všechny načtené backendy a vyhodí chybu toho posledního, takže u rozbitého
JSON přišla chyba parseru YAML. Teď z ní vzniká `ConfigError` s textem
`cannot read configuration`, jak ho popisuje `CHYBY-agenta.md`.

### Etapa 10 – Aktuální statistiky z information_schema
**Účel:** Číst `TABLE_ROWS` a `UPDATE_TIME` na MySQL 8 aktuální, ne z mezipaměti obnovované jednou denně.
**Řeší:** UC4-R7
**Kroky:**
1. Nastavit v `Collector.connect()` hned po připojení `SET SESSION information_schema_stats_expiry = 0`; chybu `ER_UNKNOWN_SYSTEM_VARIABLE` serveru bez této proměnné přejít, jinou chybu nechat projít.
2. Upravit `FakeConnection` v testech collectoru, aby příkazy `SET` zaznamenávala zvlášť a uměla na ně odpovědět chybou.
3. Napsat testy: nastavení po připojení, nastavení znovu po novém připojení, přechod přes neznámou proměnnou, propuštění jiné chyby.
4. Doplnit `NAVRH-zabbixvms.md` o mezipaměť statistik MySQL 8.
5. Zvýšit verzi balíčku na 0.2.2.
6. Ručně ověřit na serveru s MySQL 8: `vms.raw_write_age` drží malé hodnoty i při přepnutí tabulek a odpovídá `UPDATE_TIME`, který ukazuje Workbench po obnovení.

**Stav:** hotovo. Testy prošly a databázové testy proti lokální MySQL 5.7 ověřily, že agent
chybu neznámé proměnné přejde. Ruční krok 6 prošel: na serverech s MySQL 8 chodí stáří
zápisu aktuální i přes přepnutí tabulek, takže UC4-R7 je Hotovo.

Na tuhle příčinu se přišlo oklikou. Nejdřív to vypadalo, že agent při přepnutí tabulek
vybírá tu starou, pak na commit nové tabulky zdržený exportem. Rozhodl až údaj, že i na
dalších serverech se tabulka plní, `UPDATE_TIME` přitom stojí a po obnovení ve Workbenchi
je čerstvý. Pozor tedy u každé hodnoty ze statistik `information_schema` na MySQL 8:
bez tohoto nastavení je až den stará.

### Etapa 11 – Připojení bez otevřené transakce
**Účel:** Aby agent při dlouhém běhu na jednom připojení neviděl databázi ve stavu, v jakém byla při jeho prvním dotazu.
**Řeší:** UC4-R8
**Kroky:**
1. Připojovat se v `Collector.connect()` s `autocommit=True`.
2. Doplnit test parametrů připojení a test, že připojení běží v režimu autocommit.
3. Napsat test proti testovací databázi, že `@@autocommit` připojení agenta je 1.
4. Doplnit `NAVRH-zabbixvms.md` o snímek transakce v InnoDB a v `information_schema` MySQL 8.
5. Zvýšit verzi balíčku na 0.2.3.
6. Ručně ověřit na serveru s MySQL 8: po přepnutí tabulek surových dat a po smazání staré tabulky hlásí agent bez restartu služby správný počet tabulek i stáří zápisu.

**Stav:** hotovo. Testy prošly. Příčinu potvrdil server: služba na připojení otevřeném od
svého startu hlásila u TG42 dvě tabulky surových dat, nové připojení vidělo jednu a po
restartu služby hlásila jednu i ona. Ruční krok 6 prošel: agent přečkal přepnutí tabulek
i smazání staré tabulky bez restartu služby a hlásil správný počet tabulek i stáří zápisu,
takže UC4-R8 je Hotovo.

### Etapa 12 – Nová tabulka surových dat bez zápisu
**Účel:** Nehlásit chybu zápisu ve chvíli, kdy systém novou tabulku surových dat založil, ale ještě do ní nezapsal.
**Řeší:** UC6-R4, UC6-R5
**Kroky:**
1. Číst v dotazu na tabulky surových dat i `CREATE_TIME` a držet ho v `RawTable`.
2. Počítat stáří zápisu nejnovější tabulky bez `UPDATE_TIME` od `CREATE_TIME`, dokud od něj neuplynula minuta (`FRESH_RAW_TABLE`).
3. Doplnit `FakeConnection` v testech collectoru o `CREATE_TIME`.
4. Napsat testy: tabulka bez zápisu mladší než minuta, tabulka právě minutu stará, mladá tabulka se zápisem, minuta od `CREATE_TIME` a ne od data v názvu, tabulka bez `CREATE_TIME`.
5. Doplnit `NAVRH-zabbixvms.md` a `NAVOD-zabbix.md`.
6. Zvýšit verzi balíčku na 0.2.4.
7. Ručně ověřit na serveru: při přepnutí tabulek surových dat se neozve Chyba zápisu surových dat.

**Stav:** hotovo. Testy prošly, takže UC6-R4 i UC6-R5 jsou Hotovo; UC6-R4 se kvůli úpravě
DoD vracel na Zbývá. Proti lokální MySQL 5.7 se potvrdilo, že právě založená InnoDB tabulka
má `UPDATE_TIME` NULL a `CREATE_TIME` vyplněný: dřív z toho bylo stáří zápisu jeden měsíc,
teď 0 s. Ruční krok 7 prošel: první přepnutí tabulek surových dat s verzí 0.2.4 se na
serveru obešlo bez Chyby zápisu surových dat.

### Etapa 13 – Sledování UPS serveru
**Účel:** Odesílat nabití baterie UPS z Eaton IPP na host serveru a hlásit chybu napájení.
**Řeší:** UC2-R9, UC3-R1, UC7-R1, UC7-R2, UC7-R3, UC7-R4, UC7-R5, UC7-R6, UC7-R7
**Kroky:**
1. Přidat do `config.py` třídy `ServerConfig` (`host`, `ups`) a `UpsConfig` (`enabled`, `url`, `login`, `password`) a člen `server` do `Config`.
2. Kontrolovat v `Config.validate()`, že zapnuté sledování UPS má neprázdný `host`.
3. Zařadit skupinu `server` mezi položky z novější verze, doplňovanou s prázdným `host` a `enabled: false`; doplnit ji do `data/config_default.json`.
4. Napsat testy konfigurace: načtení bez skupiny `server`, odmítnutí zapnutého UPS bez `host`, doplnění skupiny přes `complete-config`, uložení a načtení se shodnými hodnotami.
5. Vytvořit `ups.py` s třídou `IppClient`: přihlášení přes `queryLoginChallenge` a `loginUser` s HMAC-SHA1, spojení přes `urllib` bez ověření certifikátu, `sessionID` držené mezi cykly a jedno nové přihlášení při odmítnuté session.
6. Implementovat v `IppClient` čtení uzlů přes `loadNodeList` a `loadNodeData`, výběr uzlů s `UPS` v `System.Tag` a nejnižší `UPS.PowerSummary.RemainingCapacity`.
7. Vyhodit výjimku s popisem při nedostupném IPP, odmítnutém přihlášení, odpovědi v neočekávaném tvaru, IPP bez uzlu UPS a uzlu s `System.CommunicationLost` rovným 1.
8. Vytáhnout z `localhost.har` odpovědi IPP bez session ID do testovacích dat a `localhost.har` smazat.
9. Napsat testy `IppClient` proti falešnému HTTP serveru: výpočet hesla proti ručně spočítanému vzoru, přihlášení a znovupoužití session, nové přihlášení po odmítnuté session, nejnižší nabití přes dvě UPS, každá chyba podle kroku 7.
10. Rozlišit v `metrics.py` metriky turbín a serveru, doplnit `ups.charge`, trigger Chyba napájení a makro `{$VMS.UPS.CHARGE.MIN}`.
11. Umožnit v `sender.py` odeslání hodnot na host serveru podle `server.host`.
12. Rozdělit cyklus v `agent.py` na část turbín a část serveru, každou s vlastním `vms.agent_status` a `vms.agent_error`; při chybě IPP neodeslat `ups.charge`, zalogovat ji a ohlásit na hostu serveru.
13. Napsat testy agenta: chyba IPP nezmění stav turbín, chyba databáze nezmění stav serveru ani odeslání `ups.charge`, obnovení po chybě IPP bez restartu, vypnuté UPS nic neposílá, nedostupný Zabbix se na host serveru nehlásí.
14. Doplnit test katalogu, že klíče odesílané na hosty turbín a na host serveru odpovídají jejich tabulkám v PRS.
15. Generovat v `template.py` druhou šablonu „VMS zabbix agent server" se svými položkami, triggery, makrem a value map stavu agenta; šablonu turbín nechat beze změny a přegenerovat `data/zabbix_template.yaml`.
16. Napsat testy šablony serveru a triggeru Chyba napájení: právě metriky, triggery a makra z UC7, problém pod 50 %, bez problému při 50 %, beze změny šablony turbín.
17. Doplnit `NAVOD-zabbix.md` o založení hostu serveru, přiřazení šablony serveru, makro meze nabití a nastavení skupiny `server`; doplnit `CHYBY-agenta.md` o chyby čtení z IPP a `NAVRH-zabbixvms.md` o modul `ups.py`.
18. Zvýšit verzi balíčku na 0.3.0.
19. Ručně ověřit na serveru s IPP 1.73 a UPS na USB: `ups.charge` v Zabbixu se shoduje s nabitím ve webovém rozhraní IPP a po zastavení služby IPP se na hostu serveru ohlásí chyba.

**Stav:** kroky 1 až 18 hotové, testy prošly (401). UC2-R9, UC3-R1, UC7-R1, UC7-R3, UC7-R4,
UC7-R6 a UC7-R7 jsou Hotovo. Zbývá ruční krok 19 na serveru a import šablony do Zabbixu:
UC7-R2 čeká na shodu `ups.charge` s webovým rozhraním IPP, UC7-R5 na to, že se soubor se
dvěma šablonami naimportuje bez ruční úpravy. Heslo do IPP musí být ASCII: vlastní SHA1
v `libs/utils.js` IPP se se standardním shoduje jen pro ASCII, ověřeno spuštěním pod Windows
Script Host. Jak IPP odmítá vypršelou session, se zaznamenat nepodařilo, a tak se agent
po jakémkoli selhání čtení nad starou session jednou znovu přihlásí; na serveru stojí za to
v logu ověřit, že se po vypršení session nabití dál hlásí.

**První nasazení na server (verze 0.3.0):** přihlášení k IPP prošlo, ale IPP zavřel spojení
u každého `getNodeData`. Diagnostika na serveru ukázala, že IPP obslouží datové služby jen se
session v cookie `sessionID` a dotaz bez ní odmítne zavřením spojení. HAR z Edge cookie
neobsahoval. Verze 0.3.1 posílá session i v cookie, po zavřeném spojení se znovu přihlásí
a adresy zkouší v pořadí IPv4 před IPv6: na serveru stálo každý dotaz na `localhost` 2 sekundy
čekání na `::1`.

**Ověření na serveru (verze 0.3.1, 2026-09-28):** agent se k IPP připojí a odesílá data do
Zabbixu, `ups.charge` se shoduje s nabitím ve webovém rozhraní IPP a soubor se dvěma
šablonami se naimportoval bez ruční úpravy. Ruční krok 19 tím prošel, takže UC7-R2 i UC7-R5
jsou Hotovo a etapa 13 je dokončená.

### Etapa 14 – Stav agenta jen na hostu serveru
**Účel:** Přesunout `vms.agent_status` a `vms.agent_error` z hostů turbín na host serveru a nahradit trigger na chybějící data.
**Řeší:** UC3-R1, UC3-R4, UC4-R1, UC5-R3, UC5-R4, UC7-R1, UC7-R4, UC7-R5, UC7-R7
**Kroky:**
1. Odebrat z `metrics.py` obě metriky a tři agentní triggery ze sady turbín, ponechat je v sadě serveru; přidat trigger `Z hostu nepřišla žádná hodnota 5m` s `nodata` na `vms.speed`, priorita HIGH.
2. Vyžadovat v `Config.validate()` neprázdný `server.host` bez ohledu na `server.ups.enabled`, s hláškou o chybějícím hostu serveru; upravit doplňování skupiny `server` a `data/config_default.json`.
3. Napsat testy konfigurace: odmítnutí prázdného `host` při vypnutém i zapnutém UPS, odmítnutí konfigurace bez skupiny `server`.
4. Sloučit v `agent.py` stav turbín a serveru do jednoho stavu cyklu (nejhorší z nich, texty spojené středníkem) a odesílat ho jen na `server.host`, i při vypnutém UPS; nedostupný Zabbix dál nehlásit.
5. Předřadit textům chyb a varování týkajícím se turbíny její název (`<název turbíny>: <text>`), chyby spojení s databází a IPP nechat bez názvu; text zkrátit na 255 znaků a shodně zalogovat.
6. Zachytit v `agent.py` výjimku čtení jedné turbíny s jejím názvem, aby ho text chyby podle kroku 5 obsahoval.
7. Napsat testy agenta: stav se posílá jen na host serveru a ne na hosty turbín, posílá se i při vypnutém UPS, nejhorší stav z DB a IPP, texty obou chyb společně, název turbíny v textu a jeho absence u chyby DB a IPP, zkrácení na 255 znaků, chyba IPP nezastaví odeslání turbín a chyba DB nezastaví `ups.charge`.
8. Odebrat v `template.py` z šablony turbín položky obou metrik, jejich triggery a value map; přidat trigger na `vms.speed`; šablonu serveru ponechat a přegenerovat `data/zabbix_template.yaml`.
9. Upravit testy katalogu, triggerů a šablon: klíče turbín a serveru odpovídají tabulkám v PRS, šablona turbín neobsahuje agentní metriky ani value map, šablona serveru obsahuje value map, právě triggery z tabulek, trigger `nodata` na `vms.speed`.
10. Doplnit `NAVOD-zabbix.md` o povinný host serveru i bez UPS a o nový trigger; upravit `CHYBY-agenta.md` (stav agenta na hostu serveru, název turbíny v textu) a `NAVRH-zabbixvms.md`.
11. Zvýšit verzi balíčku na 0.4.0, sestavit balíček podle kapitoly Build v `CLAUDE.md` a zkontrolovat složku `offline`.
12. Ručně ověřit na serveru po importu obou šablon: stav agenta chodí jen na host serveru, po zastavení databáze se na něm ohlásí chyba s názvem turbíny a na hostu turbíny po 5 minutách bez `vms.speed` naskočí trigger `Z hostu nepřišla žádná hodnota 5m`.

**Stav:** kroky 1 až 11 hotové, testy prošly (425), balíček 0.4.1 je sestavený a v `offline` je
jediný wheel. UC3-R1, UC4-R1, UC5-R3, UC5-R4, UC7-R1, UC7-R4 a UC7-R7 jsou Hotovo. Zbývá
ruční krok 12 na serveru: UC3-R4 a UC7-R5 čekají na to, že se soubor se dvěma šablonami
naimportuje bez ruční úpravy. Při importu nad verzí 0.3.x je potřeba zaškrtnout
**Delete missing**, jinak na hostech turbín zůstanou staré položky stavu agenta a trigger
na ně; upozorňuje na to `NAVOD-zabbix.md`. `complete-config` a načtení konfigurace doplní
chybějící nebo prázdný `server.host` jako `<location>_server`; jméno je třeba na serveru
zkontrolovat proti hostu v Zabbixu.

**Ověření na serverech (verze 0.4.1):** balíček se nasadil na všechny servery, obě šablony se
naimportovaly do Zabbixu a vše funguje. Ruční krok 12 tím prošel, takže UC3-R4 i UC7-R5 jsou
Hotovo a etapa 14 je dokončená.

### Etapa 15 – Sledování trendových dat
**Účel:** Odesílat `vms.trend_age` z tabulky trendových dat levným dotazem a hlásit chybu trendových dat.
**Řeší:** UC2-R9, UC3-R4, UC5-R4, UC8-R1, UC8-R2, UC8-R3, UC8-R4, UC8-R5, UC8-R6
**Kroky:**
1. Přidat do `DatabaseConfig` pole `trend_table` (výchozí `dukovany_local`) a `trend_window` (výchozí 10000, rozsah 1000 až 1000000) a do `Turbine` pole `trend_signals` (výchozí prázdný seznam).
2. Odmítnout v `validate()` `trend_window` mimo rozsah a položku `trend_signals`, která není celé číslo (pravdivostní hodnota `bool` neprojde).
3. Zařadit nová pole do `ADDED_FIELDS` s výchozími hodnotami, takže je doplní `fill_missing()` i `complete_config()`; doplnit je do `data/config_default.json`.
4. Napsat testy konfigurace: výchozí hodnoty, uložení a načtení, načtení konfigurace bez nových polí, doplnění přes `complete-config`, odmítnutí `trend_window` mimo rozsah a neceločíselného signálu, prázdný seznam je platný.
5. Implementovat v `collector.py` čtení okna: `MAX(Id)` z primárního klíče a jeden dotaz `WHERE Id > <max> - trend_window AND SigID IN (...)` se signály všech turbín, seskupený podle `SigID` s `MAX(PTimeStamp)`; název tabulky escapovat jako identifikátor, signály předat jako parametry. Druhým malým dotazem získat `PTimeStamp` nejstaršího řádku okna.
6. Implementovat výpočet stáří podle UC8-R3 přes stávající výpočet z UC4-R4: signál mimo okno má stáří nejstaršího řádku okna, prázdná tabulka a nečitelný `PTimeStamp` jeden měsíc; `vms.trend_age` je největší ze stáří signálů turbíny, turbína bez signálů metriku neodesílá.
7. Převést chybějící tabulku trendových dat na chybu čtení z databáze s názvem turbíny a v tom cyklu `vms.trend_age` neodeslat.
8. Přidat do `metrics.py` metriku `vms.trend_age` do sady turbín a trigger Chyba trendových dat (`last>5m`, HIGH, závislý na Turbína pod nominálními otáčkami); přegenerovat `data/zabbix_template.yaml` s `PYTHONPATH=src`.
9. Napsat testy collectoru proti podvrženým objektům: okno z `MAX(Id)`, jeden dotaz pro signály více turbín, největší stáří přes signály, signál mimo okno s dolní mezí, prázdná tabulka, nečitelný `PTimeStamp`, turbína bez signálů nic neodešle, budoucí čas jako nula, chybějící tabulka jako chyba.
10. Napsat testy katalogu a šablony: klíče turbín odpovídají tabulce v PRS včetně `vms.trend_age`, šablona obsahuje právě triggery z tabulky, závislost nového triggeru na otáčkách, stáří přesně 5 minut bez problému.
11. Napsat databázové testy (značka `db`) nad dočasnou tabulkou téhož tvaru jako `dukovany_local`, kterou test založí a smaže: čtení signálů v okně, signál mimo okno, `EXPLAIN` dotazu používá jen rozsah primárního klíče. Lokální `dukovany_local` zatím data nemá, dokud se do ní nezkopírují ze serveru; testy se na ní nezakládají.
12. Napsat měřicí test (značky `db` a `slow`) nad dočasnou tabulkou s alespoň 5 miliony řádků: dotaz trvá nejvýš 100 ms i při signálu mimo okno; ve výchozím běhu se přeskočí.
13. Doplnit dokumentaci: `NAVOD-zabbix.md` (`trend_table`, `trend_window`, `trend_signals`, velikost okna, trigger za klidu turbíny), `CHYBY-agenta.md` (chybějící tabulka trendových dat), `NAVRH-zabbixvms.md` (čtení okna podle `Id`) a úvod `README.md`.
14. Zvýšit verzi balíčku na 0.5.0, sestavit balíček podle kapitoly Build v `CLAUDE.md` a zkontrolovat složku `offline`.
15. Po zkopírování dat ze serveru do `dukovany_local` ověřit lokálně: `vms.trend_age` pro signály `[-4058, -4060, -4071, -4072, -4075, -4083]`, `EXPLAIN` a čas dotazu.
16. Ručně ověřit na serveru po importu šablon: `vms.trend_age` chodí na host turbíny, zastavení zápisu jednoho signálu zvýší hodnotu nad 5 minut a naskočí Chyba trendových dat, při stojící turbíně se trigger neuplatní.

**Stav:** kroky 1 až 15 jsou hotové, testy prošly (483, jeden přeskočený je měřicí test),
balíček 0.5.0 je sestavený a v `offline` je jediný wheel. UC2-R9, UC8-R1, UC8-R2, UC8-R3,
UC8-R4 a UC8-R6 jsou Hotovo. UC8-R5, UC3-R4 a UC5-R4 čekají na import šablony a krok 16. Měřicí test na 5 milionech řádků
(`ZABBIXVMS_SLOW_TESTS=1 pytest -m slow`) prošel za 20 s, z toho téměř všechno je plnění
tabulky; čtení samo se vešlo do 100 ms.

Co stojí za zapamatování: lokální `dukovany_local` nemá primární klíč na `Id`, přestože
servery ho mají, takže na ní `EXPLAIN` ukazuje průchod celou tabulkou. Před naplněním
ji doplnit (`ALTER TABLE dukovany_local ADD PRIMARY KEY (Id)`), jinak bude lokální ověření
v kroku 15 pomalé a nevypovídající. Chybějící tabulka trendových dat je samostatná chyba
(stav agenta 2): `vms.trend_age` se neodešle, ale cyklus pokračuje a ostatní metriky všech
turbín jdou dál. Collector na to má `errors` vedle `warnings`.

**Ověření na skutečných datech (krok 15, 2026-10-01):** `dukovany_local` má 3,77 milionu řádků
za týden (asi 6 řádků za sekundu), primární klíč `Id` a 46 signálů. Plán obou dotazů je
`range` přes `PRIMARY` pro okna 1000, 10000 i 100000 řádků. Čtení šesti signálů trvá
v okně 1000 řádků 1 až 4 ms, v okně 10000 3 až 6 ms a v okně 100000 27 až 31 ms. Všech šest
signálů je v každém z těch oken; pomalé `-4075` a `-4083` zapisují asi jednou za minutu.
Okno 1000 řádků sahá jen necelé 3 minuty, pod 5 minut, takže tak malé se nastavit nemá;
výchozích 10000 řádků pokrývá 27 minut.

Skutečná tabulka má `PTimeStamp` typu `DATETIME` (a `PMilliSec` jako `char(3)`), ne text
jako první pracovní kopie. Kód četl jen text a u každého signálu by hlásil jeden měsíc;
zachytilo to až spuštění nad skutečnými daty. Teď čte `datetime` i text a testovací tabulka
v databázových testech má sloupec stejného typu jako server.

**Posun času razítka (verze 0.5.1, 2026-10-02):** na serveru ukazovalo stáří čerstvě
zapisovaného signálu přes hodinu. Zapisovací software razítkuje `PTimeStamp` trvale UTC+1
a na letní čas nepřechází, takže je v létě o hodinu za hodinami serveru. Do skupiny
`database` přibylo `trend_utc_offset` (výchozí 1, `null` = čas serveru) a `trend_timestamp()`
razítko jako čas v pevném pásmu převádí na místní čas serveru. Úprava měla DoD UC8-R1,
UC8-R3 a UC2-R9. UC8-R1 a UC2-R9 jsou po testech zase Hotovo, UC8-R3 zůstává Zbývá, dokud se
na serveru neověří, že čerstvě zapisovaný signál má malé stáří. Testy kontrolují zimní i letní
čas i okolí obou přechodů pomocí vlastní zóny CET/CEST, protože na stroji není `tzdata`.

**Ověření na serverech (verze 0.5.1, 2026-10-02):** balíček je nasazený, agent loguje
`vms.trend_age` a trigger Chyba trendových dat se ozývá. Ruční krok 16 tím prošel, takže
UC8-R3, UC8-R5, UC3-R4 a UC5-R4 jsou Hotovo a etapa 15 je dokončená.

### Etapa 16 – UPS ze `status.json` IPP 2.0
**Účel:** Číst nabití UPS ze souboru `status.json` IPP 2.0, když `server.ups.url` není webová adresa; čtení z webu IPP 1.x zůstává.
**Řeší:** UC7-R8, UC7-R9, UC7-R10
**Kroky:**
1. Přidat do `ups.py` třídu `IppStatusFile` s metodou `charge()` a stejnými výjimkami jako `IppClient` (`IppError`, `CommunicationLost`); čas měření předávat zvenku kvůli testům.
2. Číst soubor jako UTF-8 JSON; při neplatném JSON ho přečíst ještě jednou, až pak hlásit chybu.
3. Kontrolovat číselné `time` (ms od epochy) a stáří nejvýš 300 s proti času měření.
4. Brát jako UPS zařízení v `devices` s aspoň jedním klíčem `UPS.*`; `System.CommunicationLost` = 1 jako `CommunicationLost`; vrátit nejnižší `UPS.PowerSummary.RemainingCapacity`, chybějící nebo nečíselné jako chybu.
5. Uvádět v textu každé chyby cestu k souboru.
6. Přidat do `ups.py` funkci, která podle `url` (`http://`/`https://` bez ohledu na velikost písmen) vrátí `IppClient`, jinak `IppStatusFile`; použít ji v `agent.py` místo přímého `IppClient`.
7. Kontrolu ASCII hesla v `Config.validate()` dělat jen pro webovou adresu.
8. Uložit do `tests/data/ipp/status.json` ukázku z IPP 2.0 se smyšlenou IP adresou a sériovým číslem.
9. Napsat testy `IppStatusFile`: nabití z ukázky, nejnižší přes dvě UPS, zařízení bez `UPS.*` se nepočítá, každá chyba z UC7-R9 včetně stáří těsně pod a nad 5 minut, neplatný JSON napoprvé a platný napodruhé projde, cesta v textu chyby, obnovení po opravě souboru.
10. Napsat testy výběru zdroje podle `url` a konfigurace: cesta s prázdným a ne-ASCII heslem je platná, webová adresa s ne-ASCII heslem dál neplatná; test agenta, že chyba souboru se hlásí na hostu serveru jako u IPP.
11. Doplnit `NAVOD-zabbix.md` o nastavení pro IPP 2.0 (cesta, výchozí umístění, zdvojená zpětná lomítka), `CHYBY-agenta.md` o chyby UC7-R9 a `NAVRH-zabbixvms.md` o druhý zdroj v `ups.py`.
12. Zvýšit verzi balíčku na 0.6.0 a sestavit ho podle `CLAUDE.md`.
13. Ručně ověřit na serveru s IPP 2.0: `ups.charge` v Zabbixu se shoduje s `RemainingCapacity` v `status.json` a po zastavení služby IPP se do 5 minut ohlásí chyba stáří souboru.

**Stav:** kroky 1 až 12 jsou hotové, testy prošly (533, 15 přeskočených databázových testů
bez hesla k testovací databázi), balíček 0.6.0 je sestavený a v `offline` je jediný wheel.
UC7-R9 a UC7-R10 jsou Hotovo. UC7-R8 čeká na ruční krok 13 na serveru s IPP 2.0. Ukázka
`status.json` ze serveru se přečetla se 100 %.

**Ověření na serveru (verze 0.6.0, 2026-12-14):** na serveru s IPP 2.0 agent čte
`status.json` a vše funguje. Ruční krok 13 tím prošel, UC7-R8 je Hotovo a etapa 16 je
dokončená.

### Etapa 17 – Opakované čtení zamčeného `status.json`
**Účel:** Nehlásit chybu, když se čtení `status.json` potká se zápisem IPP a Windows vrátí `Permission denied`.
**Řeší:** UC7-R9
**Kroky:**
1. V `IppStatusFile` po odepřeném přístupu soubor po půl sekundě přečíst ještě jednou, stejně jako po neplatném JSON; chybějící soubor hlásit hned.
2. Napsat testy se skutečně zamčeným souborem: zámek uvolněný před druhým čtením projde, trvající zámek je chyba s cestou k souboru.
3. Upravit `CHYBY-agenta.md` a `NAVRH-zabbixvms.md`.
4. Zvýšit verzi balíčku na 0.6.1 a sestavit ho podle `CLAUDE.md`.

### Etapa 18 – Přítomnost napájecího napětí UPS
**Účel:** Odesílat z obou verzí IPP, zda má UPS napájecí napětí, a hlásit jeho výpadek.
**Řeší:** UC7-R11, UC7-R12, UC7-R13
**Kroky:**
1. V `ups.py` nahradit `charge()` obou tříd metodou `state()`, která z jednoho čtení vrátí nabití i `ACPresent`, u více UPS nejhorší hodnotu každého z nich; chybějící nebo jiné než 0 a 1 je `IppError`.
2. V `agent.py` odesílat `ups.ac_present` spolu s `ups.charge`.
3. Do `metrics.py` doplnit metriku a trigger AC not present a přegenerovat `zabbix_template.yaml`.
4. Napsat testy obou zdrojů (1, 0, více UPS, chybějící a neplatná hodnota), odeslání agentem, triggeru a šablony.
5. Doplnit `NAVOD-zabbix.md`, `CHYBY-agenta.md`, `NAVRH-zabbixvms.md` a `README.md`.
6. Zvýšit verzi balíčku na 0.7.0 a sestavit ho podle `CLAUDE.md`.
7. Ručně ověřit na serveru s IPP 1.73 i s IPP 2.0: `ups.ac_present` je 1, po odpojení UPS od napájení 0 a ozve se AC not present.

**Stav:** kroky 1 až 6 jsou hotové. UC7-R12 a UC7-R13 jsou Hotovo. UC7-R11 čeká na ruční
krok 7: ukázky z obou verzí IPP mají `ACPresent` 1, hodnota 0 při výpadku na skutečné UPS
ještě ověřená není.

**Ověření na serveru (verze 0.7.0, 2026-12-22):** ruční krok 7 prošel, UC7-R11 je Hotovo
a etapa 18 je dokončená.
