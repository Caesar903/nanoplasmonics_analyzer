# Nanoplasmonik-Analyzer – Benutzerhandbuch

Version 7.2 · Auswertung von Dunkelfeld-Mikrospektroskopie an plasmonischen
Nanostrukturen

## 1. Installation und Start

Python 3.10 oder neuer wird benötigt.

**Start:** `python -m pip install -r requirements.txt` (einmalig), dann
`python run.py`. Ein Messordner oder eine Projektdatei kann als Argument
übergeben werden.

Die Oberfläche verwendet ein festes helles Design, unabhängig vom hellen oder
dunklen Windows-Modus. Seiten, die nicht in das Fenster passen, erhalten
Rollbalken.

Das Programm liest Messdateien nur. Es schreibt nie in den Messordner und
überschreibt beim Export keine vorhandenen Dateien.

## 2. Aufbau

Links stehen die Arbeitsschritte, in der Mitte die Daten und Diagramme. Die
kleinen **?**-Schaltflächen erklären jede Einstellung und jedes
Rechenverfahren (Maus darüber: Kurzfassung; Klick: Formel, Größen, Annahmen,
Grenzen, Fehlerquellen). Die Statuszeile zeigt Rechenvorschrift, Datenquelle
und Wellenlängenachse.

| Seite        | Zweck                                                 | Kürzel |
| ------------ | ----------------------------------------------------- | ------ |
| Messdaten    | Import, Metadaten prüfen und korrigieren              | Strg+1 |
| Referenzen   | Untergrund, Weißlicht, Dunkelmessungen zuordnen       | Strg+2 |
| ROI und Bild | Datenquelle, Auswertebereich, Entzerrung              | Strg+3 |
| Kalibrierung | Wellenlängenachse aus Lampenlinien                    | Strg+4 |
| Auswertung   | Rechenvorschrift wählen und bearbeiten                | Strg+5 |
| Messreihen   | Filtern, vergleichen, Statistik, Resonanz gegen Länge | Strg+6 |
| Peak-Analyse | Peaks erkennen und anpassen                           | Strg+7 |
| Diagramm     | Abbildung gestalten und exportieren                   | Strg+8 |
| Export       | Stapelexport, Projektbericht                          | Strg+9 |

Weitere Kürzel: Strg+I Ordner importieren · Strg+O/S Projekt öffnen/speichern ·
F5 neu berechnen · Strg+E Abbildung exportieren · F1 Kurzanleitung.

## 3. Messdaten importieren

*Ordner importieren …* durchsucht den Ordner samt Unterordnern. Die
**Importvorschau** zeigt je Datei: Messtyp, Probe, Breite, Länge,
Polarisation, Belichtungszeit, Zentralwellenlänge, Position, Nummer,
vorhandene Daten (DAT, Bild) und Hinweise. Jede Angabe lässt sich per
Doppelklick ändern; geänderte Werte erscheinen fett und bleiben bei erneutem
Import erhalten.

Erkanntes Dateinamensschema der Aufnahmesoftware:

`70_110_parallel_5s_at_650.00nm_cut_at_0.00Y_01`

| Teil                                       | Bedeutung                                                                      |
| ------------------------------------------ | ------------------------------------------------------------------------------ |
| `70_110`                                   | Breite 70 nm, Länge 110 nm (aus dem Verlauf der Spektren abgeleitet, änderbar) |
| `parallel` / `senkrecht` / `unpolarisiert` | Polarisation                                                                   |
| `5s`, `0_02_s`, `500ms`                    | Belichtungszeit                                                                |
| `at_650.00nm`                              | Zentralwellenlänge des Spektrometers                                           |
| `cut_at_0.00Y`                             | Schnittposition der Aufnahmesoftware                                           |
| `01`                                       | laufende Nummer                                                                |

`Darks…`, `Hintergrund…`, `Weisslicht…(mit/ohne Probe)` und `Ne_Ar…` werden
als Dunkel-, Untergrund-, Weißlicht- und Lampenmessung erkannt. Farbbilder
(`.tif`) gelten als Übersichtsbilder, Bildschirmfotos werden als solche
gekennzeichnet. Dateien, die keinem Schema folgen, werden markiert statt
geraten. Eigene Schemata: *Extras > Dateinamensschemata*.

## 4. Referenzen

Für jede Probe schlägt das Programm Referenzen vor und zeigt den Status:

* **eindeutig** – genau eine passende Messung
* **mehrdeutig** – mehrere gleichwertige; bitte wählen (im mitgelieferten
  Datensatz: Weißlicht „mit Probe“ und „ohne Probe“). Über *Mehrdeutiges
  Weißlicht für alle auflösen* geht das in einem Schritt.
* **abweichend** – beste Messung weicht ab (Belichtung, Polarisation …)
* **interpoliert** – keine Dunkelmessung mit dieser Belichtungszeit; lineares
  Dunkelmodell aus den vorhandenen
* **fehlt** / **manuell**

Wichtig: Das Dunkelsignal besteht aus einem festen Sockel (hier etwa 100
Zählwerte) und einem zeitabhängigen Anteil. Eine Dunkelmessung gehört
deshalb immer zu einer Belichtungszeit: D_S zur Probe, D_B zum Untergrund,
D_W zum Weißlicht.

## 5. ROI und Bild

**Datenquelle „Gerätespektrum (.dat)“** verwendet das gespeicherte Spektrum
(schnell, feste ROI). **„Kamerabild + ROI“** berechnet das Spektrum aus dem
16-Bit-Bild für eine frei wählbare ROI und liefert zusätzlich die Streuung
zwischen den Zeilen als Unsicherheit. Die ROI wird im Bild aufgezogen oder
eingegeben und gilt für alle Messungen oder nur für die gewählte. Die Zeile
„Kontrolle“ vergleicht Bild-ROI und .dat-Spektrum.

Unter dem Bild steht wahlweise das Spektrum der ROI oder der gemessene
Linien- bzw. Spurverlauf. Über *Fenster* lässt sich das Bild groß öffnen.

### Geometrische Entzerrung

Im Kamerabild sollte eine Spektrallinie senkrecht und die Spur einer Struktur
waagerecht verlaufen. 

1. **Messen:** Ein Bild mit klarer Struktur wählen (Kalibrierlampe für
   Linien), *Linie anklicken* bzw. *Spur anklicken* drücken und die Struktur
   im Bild anklicken. Das Programm sucht sie von dort aus in jeder Zeile bzw.
   Spalte und bestimmt ihre Lage als Schwerpunkt oberhalb der halben Höhe.
2. **Prüfen:** Im Bild erscheinen die gefundenen Positionen als Punkte –
   orange, wenn sie verwendet werden, grau, wenn die Struktur dort zu schwach
   ist oder der Punkt ein Ausreißer ist – und das angepasste Polynom (Grad 2
   bis 4 wählbar) als Linie. Das Diagramm darunter zeigt denselben Verlauf
   vergrößert. Angegeben werden die Zahl der verwendeten Zeilen, der Bereich
   der Verschiebung und die Streuung der Punkte um die Kurve (RMS).
3. **Anwenden:** Erst mit dem Haken wird entzerrt. Wo keine Punkte verwendet
   wurden, ist die Kurve eine Extrapolation.

Die Linienkorrektur verschiebt jede Zeile als Ganzes. Bei schmaler ROI ist sie meist unnötig; wichtig wird sie bei
hohen ROIs. Die **Bildansichten** zeigen die Wirkung der Korrekturschritte;
es sind Diagnosebilder, keine kalibrierten Ortskarten.

## 6. Wellenlängenkalibrierung

Die Achse der .dat-Dateien ist eine lineare Näherung. Vorgehen: Lampenmessung
wählen, *Automatisch zuordnen*, Abweichungen prüfen (klein, ohne Trend),
*Eigene Kalibrierung verwenden* aktivieren. Einzelne Linien lassen sich per
Klick zuordnen oder entfernen. Die Wellenlängen sind Luftwellenlängen. Die
Kalibrierung gilt nur für die Zentralwellenlänge der Lampenmessung.

## 7. Auswertung und Rechenvorschriften

Eine Rechenvorschrift ist eine Folge von Schritten. Unter dem Diagramm
stehen die wirksame Formel, die Einheit, die Belichtungszeiten, die
verwendeten Messungen und alle Hinweise.

Größen in Formeln: `S` Probe, `B` Untergrund, `W` Weißlicht, `D_S`, `D_B`,
`D_W` Dunkelmessungen (`D` = `D_S`), `t_S`, `t_B`, `t_W` Belichtungszeiten in
s, `λ` Wellenlänge, `R` Ergebnis des vorherigen Schritts. Erlaubt sind
`+ − * / ^`, Klammern, `log10 ln exp sqrt abs`.

| Verfahren                                   | Formel                                      | Aussage                                                       |
| ------------------------------------------- | ------------------------------------------- | ------------------------------------------------------------- |
| Normiertes Streuspektrum (Standard)         | ((S−D_S)/t_S − (B−D_B)/t_B) / ((W−D_W)/t_W) | relative Streuintensität, frei von Lampen- und Gerätespektrum |
| Rohsignal                                   | S                                           | Kontrolle der Aussteuerung                                    |
| Dunkelkorrigierte Zählrate                  | (S−D_S)/t_S                                 | Zählwerte/s                                                   |
| Untergrundkorrigierte Zählrate              | (S−D_S)/t_S − (B−D_B)/t_B                   | Streusignal × Lampenspektrum                                  |
| S−B, S/W, (S−B)/W, (S−B)/(W−B), (S−B)/(W−D) | wie angegeben                               | einfache Verhältnisse; Warnungen beachten                     |
| log₁₀ bzw. −log₁₀ des Streuspektrums        | log10(R), −log10(R)                         | Darstellung; **keine Extinktion**                             |
| Transmissionsgrad (Hellfeld)                | ((S−D_S)/t_S) / ((W−D_W)/t_W)               | nur für Weißlicht mit/ohne Probe                              |
| Extinktion, 1−T (Hellfeld)                  | −log10(T), 1−T                              | nur für Durchlichtmessungen                                   |

Weitere Schritte: Zuschneiden, Glättung, Basislinie, Versatz, Skalierung,
Normierung, Interpolation. Mitgelieferte Verfahren sind schreibgeschützt;
beim Ändern entsteht eine eigene Kopie, die sich umbenennen, duplizieren,
löschen und in die Bibliothek (für alle Projekte) legen lässt.

Das Programm warnt unter anderem, wenn Zählwerte verschieden belichteter
Messungen ohne Zeitnormierung verrechnet werden, Einheiten nicht
zusammenpassen, ein Logarithmus auf eine einheitenbehaftete Größe wirkt,
eine Dunkelmessung nicht zur Belichtungszeit passt oder Pixel gesättigt
sind. Mathematisch nicht definierte Punkte werden gezählt und als Lücke
gezeigt – nie ersetzt oder begrenzt.

*Vergleichen mit* zeigt dieselben Messungen mit einem zweiten Verfahren;
*Rohsignale zeigen* stellt S, B, W und D neben das Ergebnis.

## 8. Messreihen

Die Seite arbeitet auf einer Gruppe von Messungen, immer mit der aktiven
Rechenvorschrift.

**1 · Messungen auswählen:** Filter nach Breite, Länge, Polarisation,
Belichtung, Probe, Position und Nummer; in der Tabelle an- und abhaken. Eine
Auswahl lässt sich unter einem Namen speichern.

**2 · Auswerten** – jede Schaltfläche wirkt auf die angehakten Messungen:

| Schaltfläche            | Wirkung                                                                                                                                     |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| Spektren überlagern     | zeichnet alle in ein Diagramm (ab 9 Kurven Legende außen, ab 21 ausgeblendet)                                                               |
| Mittelwert und Streuung | punktweiser Mittelwert, Band ± Standardabweichung                                                                                           |
| Resonanzen bestimmen    | passt je Messung einen Peak an (Modell der Seite „Peak-Analyse“, Fenster je Messung automatisch) und füllt die Spalten Resonanz, FWHM, Höhe |
| Resonanz gegen Länge    | trägt die Resonanzen über der Länge auf und passt λ·m = 2·n_eff·(L + ΔL) an                                                                 |
| Tabelle speichern …     | schreibt die Resonanzen als CSV                                                                                                             |

Die **Ordnung m** gehört nur zu „Resonanz gegen Länge“: Sie ist die Ordnung
der Stehwelle im Modell λ·m = 2·n_eff·(L + ΔL). m = 1 ist die Dipolresonanz
und der Normalfall. Ein anderes m ändert weder die Gerade noch ΔL, sondern
nur den ausgegebenen Wert n_eff (proportional zu m).

**3 · Farben der Kurven** – wirkt sofort auf „Spektren überlagern“ und
„Resonanz gegen Länge“:

* *Farbschema:* Paletten mit Einzelfarben (Okabe-Ito, Tol, tab10) für
  wenige, ungeordnete Kurven; Verläufe für Reihen mit einer Ordnung.
  Viridis, Cividis, Plasma, Inferno und Magma sind gleichmäßig abgestuft und
  bleiben auch im Graustufendruck geordnet; Okabe-Ito und Cividis sind für
  Farbfehlsichtige ausgelegt. Blau–Rot hat eine neutrale Mitte und passt nur
  zu Größen mit einem sinnvollen Mittelwert. Turbo (Regenbogen) ist nicht
  gleichmäßig und kann Stufen vortäuschen. „automatisch“ nimmt Okabe-Ito bis
  vier Kurven und darüber Viridis.
* *Farben folgen:* die Größe, nach der die Kurven sortiert werden (Länge,
  Breite, Polarisation, Belichtungszeit, Position, laufende Nummer,
  Resonanzwellenlänge oder die Reihenfolge der Tabelle). Die erste Kurve
  erhält die erste Farbe, die letzte die letzte; die Legende folgt derselben
  Reihenfolge. Die Farben sind nach Rang verteilt, nicht maßstäblich nach
  dem Wert. Fehlt die Größe bei einer Messung, steht sie am Ende, und das
  Programm meldet es.
* *Farbfolge umkehren:* durchläuft das Schema rückwärts.

Dieselben Schemata stehen auf der Seite „Diagramm“ zur Verfügung.

Als Wiederholungen gelten nur Messungen, die sich allein in der laufenden
Nummer unterscheiden; andernfalls fragt das Programm vor der Mittelung nach,
weil die Streuung dann Probenunterschiede beschreibt. Anpassungen mit
Vorbehalt sind in der Tabelle mit (!) markiert, erscheinen im Längendiagramm
als graue Kreuze und gehen nicht in die Gerade ein.

## 9. Peak-Analyse

Die Seite bearbeitet eine einzelne Messung genau. Links eine Messung
anklicken, dann rechts von oben nach unten:

1. **Bereich der Anpassung:** Grenzen eingeben, *Vorschlagen* (Fenster nach
   der geschätzten Halbwertsbreite) oder *Im Diagramm wählen* und den Bereich
   aufziehen. Der blau hinterlegte Bereich wird angepasst.
2. **Modell:** Profil (Lorentz, Gauß, Voigt, Pseudo-Voigt), Basislinie
   (keine, konstant, linear, quadratisch), Anpassung über Wellenlänge oder
   Photonenenergie, optional Gewichtung mit Unsicherheiten.
3. **Peaks vorgeben (optional):** Bleibt die Tabelle leer, wird ein Peak mit
   automatischen Startwerten angepasst. Für mehrere Peaks *Suchen* oder
   *Klick im Diagramm*; Startwerte, feste Lage und Grenzen stehen in der
   Tabelle.
4. **Anpassen:** *Angezeigte Messung anpassen* oder – nach Mehrfachauswahl
   links – *Alle markierten Messungen anpassen* (je ein Peak).

Angezeigt werden Messdaten, Anpassung, Komponenten, Basislinie und Residuen
sowie R², RMSE und (gewichtet) χ²/Freiheitsgrad. Die Unsicherheiten sind
formale Werte der Anpassung ohne systematische Beiträge. Anpassungen mit
Vorbehalt erscheinen rot mit Begründung, z. B. wenn das Maximum am Rand des
Messbereichs liegt (im Datensatz: Stäbchen ab etwa 120 nm Länge bei 808 nm
Bereichsende). „Resonanzen bestimmen“ auf der Seite „Messreihen“ ist die
Stapelfassung dieser Anpassung.

## 10. Diagramm

Kurven kommen über *In Diagramm übernehmen*. Je Kurve: Name, Sichtbarkeit,
Farbe, Linienstärke und -art, Deckkraft, Marker, Reihenfolge, Skalierung,
Versatz, Unsicherheitsband, Fehlerbalken. Gestaltung: Größe, Auflösung,
Ränder, Titel, Achsen (linear/logarithmisch, Grenzen, Umkehr,
Energieachse), Striche, Gitter, Legende, Palette, Anordnung (ein Diagramm,
gestapelt, Teildiagramme nach Polarisation, Breite, Verfahren …).
Markierungen: Text, Linien, Bereiche, Peaks. Formeln in Beschriftungen in
`$…$`.

Vorlagen: Standard, Wissenschaftlicher Bericht, Publikation (ohne Titel),
Präsentation, Schwarz-Weiß sowie eigene. Export als PDF und SVG (Vektor),
PNG und TIFF. Die Vorschau zeigt die Exportgröße.

Über jedem Diagramm stehen die üblichen Matplotlib-Symbole: Haus
(ursprüngliche Ansicht), Pfeile (vorherige/nächste Ansicht), Kreuzpfeil
(Verschieben), Lupe (Zoom: Rechteck aufziehen; alternativ Strg+Mausrad,
Strg+Umschalt+Mausrad für beide Achsen), Schieberegler (Ränder und
Abstände), Kurvensymbol (Achsen, Kurven und Beschriftung bearbeiten) und
Diskette (Bild speichern). Mit den beiden Bearbeitungsknöpfen gemachte
Änderungen gelten, bis das Diagramm neu aufgebaut wird (andere Messung,
andere Kurven); dauerhafte Gestaltung gehört auf die Seite „Diagramm“.
Daneben *Daten …* (Zahlenwerte exportieren)
und *Fenster* (eigenes, frei vergrößerbares Fenster, das Änderungen
mitmacht; bei Kamerabild und Kalibrieransicht eine Momentaufnahme). Aktive
Schalter sind blau hinterlegt. Ein Klick auf einen Legendeneintrag blendet
die Kurve aus.

**Daten exportieren** speichert genau die gezeigten Zahlenwerte als Tabelle:
erste Zeile Spaltennamen, danach Bemerkungen mit `#`, dann die Daten.
Einlesen z. B. mit `numpy.genfromtxt(datei, delimiter=",", names=True)` oder
`pandas.read_csv(datei, comment="#")`. Nur für die Darstellung gesetzte
Faktoren und Versätze werden nicht angewendet, aber vermerkt.

## 11. Export und Projekte

Der **Stapelexport** schreibt je Messung eine CSV- oder TXT-Datei mit
Wellenlänge, Ergebnis, Unsicherheit und Anpassung; im Kopf stehen
Rechenvorschrift, Referenzen, Belichtungszeiten, Schritte und Hinweise.
Dazu kommen `Auswertung_Metadaten.json` und die Tabelle der
Anpassungsparameter, auf Wunsch Abbildungen.

Ein **Projekt** (`*.npa.json`) speichert Dateiverweise, korrigierte
Metadaten, Zuordnungen, ROI, Entzerrung, Kalibrierung, Rechenvorschriften,
Reihen, Anpassungseinstellungen, Diagramm und Exporteinstellungen. Pfade
sind relativ zur Projektdatei gespeichert; liegen Projekt und Daten
gemeinsam in einem Ordner, lässt sich alles verschieben. Fehlende Dateien
werden gemeldet und über *Datei > Verschobene Messdaten neu zuordnen …*
wiedergefunden. Projekte des alten Programms (bis 6.3) werden beim Öffnen
übernommen; die Zahlenwerte ändern sich dabei wegen der korrigierten
Zählwerte und Dunkelkorrektur.

