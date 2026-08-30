# Índice de Aridez Anual — Algoritmo QGIS Processing

Script de QGIS (en Python) que automatiza el cálculo del Índice de Aridez (IA = PPT / ETP) para múltiples años de forma consecutiva, a partir de rásters de Evapotranspiración (ETP) y Precipitación (PPT).

Desarrollado como parte de la tesis de maestría sobre modelado predictivo de zonas áridas y vulnerabilidad agrícola en Sinaloa (Facultad de Informática de Culiacán, Universidad Autónoma de Sinaloa).

## Qué hace

1. **Detecta automáticamente los años disponibles** leyendo los nombres de archivo en dos carpetas de entrada (una de ETP, una de PPT), buscando un patrón de 4 dígitos (`19xx`/`20xx`) — no es necesario indicar cuántos años son.
2. **Empareja ETP con PPT por año.** Los años que existan en una carpeta pero no en la otra se reportan como advertencia en el log y se omiten, sin detener el proceso.
3. **Procesa cada año válido** con el siguiente pipeline:
   - Reclasifica valores `0` a NoData (`native:reclassifybytable`)
   - Rellena NoData en dos pasadas (`gdal:fillnodata`, radios 30 y 100)
   - Reproyecta y remuestrea a 1000 m en **UTM zona 13N (EPSG:32613)** (`gdal:warpreproject`)
   - Corta por la máscara vectorial (`gdal:cliprasterbymasklayer`)
   - Calcula `IA = PPT / ETP` (`gdal:rastercalculator`)
4. **Calcula un Índice de Aridez ponderado final** — promedio simple de todos los años, con `native:cellstatistics`.
5. **Aplica automáticamente la paleta UNEP** (5 categorías de aridez) a cada capa cargada en QGIS, tanto a los mapas anuales como al ponderado — sin necesidad de un archivo `.qml` externo.

## Requisitos

- QGIS 3.x (probado en 3.44.13-Solothurn)
- GDAL (incluido con QGIS)
- Python 3.x con PyQt5 (incluido con la instalación estándar de QGIS)

## Entradas

| Parámetro | Tipo | Descripción |
|---|---|---|
| `mascara` | Capa vectorial (.shp, polígono) | Límite de corte, la misma para todos los años |
| `carpeta_etp` | Carpeta | Rásters de Evapotranspiración, nombrados `Evapo_AAAA.tif` |
| `carpeta_ppt` | Carpeta | Rásters de Precipitación, nombrados `PPT_AAAA.tif` |
| `carpeta_salida` | Carpeta | Carpeta raíz donde se crean las 3 subcarpetas de resultados |

**Convención de nombres:** el script solo necesita encontrar un número de 4 dígitos (1900–2099) en el nombre del archivo — puede estar en cualquier parte del nombre (`Evapo_1990.tif`, `Evapotranspiracion_1990_v2.tif`, etc.).

## Salidas

Dentro de la carpeta de salida se crea automáticamente:

```
<carpeta_salida>/
├── ETP_procesado/
│   └── ETP_final_<año>.tif        # ETP filtrado, reproyectado y cortado
├── PPT_procesado/
│   └── PPT_final_<año>.tif        # PPT filtrado, reproyectado y cortado
├── IA_generados/
│   └── IA_<año>.tif                # Índice de Aridez de cada año
└── IA_ponderada_<año_min>_<año_max>.tif   # Promedio de todos los años
```

Todas las capas de IA (anuales y la ponderada) se cargan automáticamente al proyecto de QGIS con la paleta de colores UNEP ya aplicada.

## Clasificación UNEP aplicada

| Rango de IA | Categoría | Color |
|---|---|---|
| < 0.05 | Hiperárida | `#c94b1a` |
| 0.05 – 0.20 | Árida | `#ef9f27` |
| 0.20 – 0.50 | Semiárida | `#fad170` |
| 0.50 – 0.65 | Subhúmeda seca | `#5dcaa5` |
| > 0.65 | Húmeda | `#378add` |

## Instalación / uso

1. Abrir QGIS → Caja de herramientas de Procesos → clic derecho → **Añadir script a la caja de herramientas**.
2. Seleccionar el archivo `.py` de este proyecto.
3. Buscar el algoritmo **"Índice de Aridez Anual (ETP + PPT + IA ponderado)"** dentro del grupo `Indice_Aridez`.
4. Completar los 4 parámetros de entrada y ejecutar.

## Notas técnicas

- **CRS fijo en metros:** la reproyección usa `EPSG:32613` (UTM 13N) de forma explícita, en vez de depender del CRS del proyecto de QGIS activo. Esto evita que el pipeline se rompa si el proyecto está en un CRS geográfico (grados) en vez de uno proyectado (metros).

- El estilo UNEP se aplica **programáticamente** con `QgsSingleBandPseudoColorRenderer` (modo discreto), no depende de un archivo `.qml` externo.
