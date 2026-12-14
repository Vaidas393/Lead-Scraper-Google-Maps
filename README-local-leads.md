# Lietuvos verslų vieši kontaktai

CSV failai pagal nutylėjimą saugomi aplanke ../leads/lithuania/. Juose yra įmonės pavadinimas, el. paštas, telefonas, svetainės būsena, svetainės arba socialinio profilio nuoroda, adresas ir „Google Maps“ nuoroda.

- all_leads.csv pateikia vieną eilutę kiekvienam el. paštui. Jei tuo adresu naudojasi kelios įmonės arba filialai, jų kontaktus rasi all_businesses.csv.
- all_businesses.csv apima ir įmones, kurioms el. pašto arba svetainės nuorodos nerasta.
- categories/ pateikia el. pašto sąrašus pagal rastas specialybes.

Būsena „Nenurodyta Google Maps“ reiškia, kad įraše svetainės nuorodos nėra. Telefonas imamas iš verslo įrašo arba iš svetainėje skelbiamo telefono nuorodos, kai įraše numerio trūksta. Lietuviški numeriai pateikiami +370 formatu.

Pirmas Lietuvos kampanijos paleidimas po atnaujinimo dar kartą peržiūri ankstesnes paieškas, kad papildytų išsaugotus el. paštus. Iki pakartotinio susiejimo senų el. paštų nauji laukai gali likti tušti. Parametrui --results-dir galima perduoti katalogą su ankstesniu leads.sqlite3. Parametras --output-dir keičia CSV katalogą, o --max-queries apriboja naujų paieškų skaičių.

Programa naudoja 238 atrinktas specialybes ir 103 Lietuvos miestus. Ji tikrina viešus verslo svetainių kontaktų puslapius ir `robots.txt`; adresą įrašo, jei jis paskelbtas viešai, o jo domenas turi MX arba A DNS įrašą. DNS patikra patvirtina domeną, bet ne konkrečios pašto dėžutės veikimą. Bendrame CSV el. paštai nedubliuojami.

Mažas bandymas, ne daugiau kaip 10 el. paštų iš viso:

```powershell
& '..\.venv\Scripts\python.exe' fast_leads.py
```

Pirmų dviejų specialybių bandymas per visus Lietuvos miestus, be 10 el. paštų ribos:

```powershell
& '..\.venv\Scripts\python.exe' fast_leads.py --pilot-specialties 2
```

Šis bandymas apima `kirpykla` ir `plaukų salonas`. Jei mieste paieška nieko neranda, programa pereina prie kito miesto. Nepavykusią Maps užklausą pabando dar kartą, po to ją praleidžia, pažymi žurnale ir palieka vėlesniam paleidimui.

Programa nenaudoja modelio API ar AI tokenų. Paieškos progresas saugomas `results/leads.sqlite3`, o el. paštai į CSV įrašomi partijomis. Pilnas visų specialybių rinkimas paleidžiamas tik gavus aiškų patvirtinimą, paslėptame fone:

```powershell
& .\start_overnight.ps1
```

Jis tęsia progresą ir sustoja ties 30 000 el. paštų arba 100 000 verslų riba. Žurnalas yra `results/fast-leads.log`, proceso PID – `results/overnight.pid`. Tvarkingai sustabdyti galima `& .\stop_overnight.ps1`; programa užbaigs pradėtą paiešką, išsaugos CSV ir sustos. Tiesioginė pilno rinkimo komanda pirmame plane yra `& '..\.venv\Scripts\python.exe' fast_leads.py --overnight`.

Prieš rinkodaros siuntimą patikrink gavėjo statusą ir laikykis taikomų tiesioginės rinkodaros taisyklių. VDAI 2026 m. paaiškinime juridinių asmenų laiškams nurodomas paprastas atsisakymas kiekviename laiške, o fiziniams asmenims – išankstinio sutikimo reikalavimas.

Kategorijų failai: `../leads/lithuania/categories/`. Šalių struktūra ir atkūrimas aprašyti `README-campaigns.md`.
