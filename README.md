# Gerber Paste → Kapton UV DXF

Application Python locale pour convertir un fichier Gerber de pâte à braser Fusion 360/Eagle en contours DXF utilisables dans LightBurn pour découpe/ablation UV de Kapton.

## Architecture demandée

Le projet est séparé en trois couches :

- `gerber_core.py` : parsing Gerber, offset, contrôle des contours, prévisualisation SVG. Aucune interface web.
- `dxf_export.py` : génération DXF ASCII en millimètres. Aucune interface web.
- `web_app.py` : IHM web locale uniquement.
- `xml_job.py` : contrat XML entre l'IHM et le moteur.
- `processor.py` : exécution batch à partir d'un XML, sans IHM.
- `app.py` : point d'entrée commun.

La communication entre l'IHM web et le moteur se fait via un fichier XML `GerberKaptonJob`. Le même XML peut être sauvegardé, repris plus tard, ou lancé directement en ligne de commande sans IHM.

## Installation

```bash
cd gerber_kapton_uv
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
# source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Puis ouvrir :

```text
http://127.0.0.1:8080
```

## Utilisation avec l'IHM web

1. Charger le fichier `solderpaste_top.gbr` ou `solerpast_top.gbr`.
2. Vérifier visuellement les ouvertures.
3. Régler l'offset par pas de `0,1 mm`.
   - offset négatif : réduit les ouvertures,
   - offset positif : agrandit les ouvertures.
4. Cliquer sur `Appliquer + mettre à jour XML`.
5. Utiliser `Sauver XML` pour garder les paramètres et pré-remplir l'IHM plus tard.
6. Utiliser `Exporter DXF` pour LightBurn.

## Utilisation sans IHM, uniquement avec XML

Créer un XML de job :

```bash
python app.py --create-xml mon_job.xml --input-gerber solderpaste_top.gbr --output-dxf kapton_stencil_offset.dxf --offset -0.1
```

Lancer le traitement sans interface :

```bash
python app.py --xml mon_job.xml
```

Le XML est mis à jour avec le rapport de validation, les warnings et une prévisualisation SVG.

## Structure du XML

Exemple minimal :

```xml
<GerberKaptonJob version="2">
  <InputOutput>
    <InputGerber>solderpaste_top.gbr</InputGerber>
    <OutputDxf>kapton_stencil_offset.dxf</OutputDxf>
    <SourceName>solderpaste_top.gbr</SourceName>
  </InputOutput>
  <Parameters>
    <OffsetMm>-0.1</OffsetMm>
    <StepMm>0.1</StepMm>
    <Units>mm</Units>
  </Parameters>
</GerberKaptonJob>
```

## Tests

```bash
python -m pytest
```

Un Gerber minimal est fourni dans `tests/sample_solderpaste_top.gbr`.

## Limites connues

Le parseur est volontairement ciblé sur les fichiers de pâte à braser : flashes `D03` avec apertures `C`, `R`, `O`, `P`. Les macros Gerber complexes `AM` et les polarités `LPC` sont signalées mais pas complètement interprétées. Si un fichier Fusion 360 utilise des macros d'aperture particulières, il faudra ajouter un cas de conversion dans `gerber_core.py`.
