"""
Indice_Aridez_calculo_anual
Grupo : Indice_Aridez
QGIS  : 3.x

Entradas:
  - Carpeta con rasters ETP     (Evapo_AAAA.tif, uno por año)
  - Carpeta con rasters PPT     (PPT_AAAA.tif, uno por año)
  - Mascara de corte (.shp)     la misma para todos los años
  - Carpeta de salida

Este codigo:
  1. Detecta los años disponibles por el nombre de archivo.
  2. Empareja ETP/PPT por año (los años sin par se omiten con advertencia).
  3. Por cada año: reclasificar ceros -> fill nodata x2 -> reproyectar a 1000 m
     (UTM 13N) -> cortar por mascara -> IA = PPT/ETP.
  4. Calcula el promedio de todos los IA y lo guarda como
     IA_ponderada_<año_min>_<año_max>.tif.
  5. Imprime en el log la tabla de area y porcentaje por clase UNEP del mapa ponderado.

Salidas (dentro de <carpeta_salida>):
  - ETP_procesado/ETP_final_<año>.tif
  - PPT_procesado/PPT_final_<año>.tif
  - IA_generados/IA_<año>.tif
  - IA_ponderada_<año_min>_<año_max>.tif
"""

import os
import re
import glob

import numpy as np
from osgeo import gdal
from PyQt5.QtGui import QColor

from qgis.core import (
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingMultiStepFeedback,
    QgsProcessingParameterVectorLayer,
    QgsProcessingParameterFile,
    QgsProcessingException,
    QgsRasterLayer,
    QgsSingleBandPseudoColorRenderer,
    QgsColorRampShader,
    QgsRasterShader,
    QgsProject,
)
from qgis import processing


# Estilo UNEP para mapas de aridez
def aplicar_estilo_unep(capa):
    items = [
        QgsColorRampShader.ColorRampItem(0.05, QColor('#c94b1a'), 'Hiperárida (< 0.05)'),
        QgsColorRampShader.ColorRampItem(0.20, QColor('#ef9f27'), 'Árida (0.05 - 0.2)'),
        QgsColorRampShader.ColorRampItem(0.50, QColor('#fad170'), 'Semiárida (0.2 - 0.5)'),
        QgsColorRampShader.ColorRampItem(0.65, QColor('#5dcaa5'), 'Subhúmeda seca (0.5 - 0.65)'),
        QgsColorRampShader.ColorRampItem(10.0, QColor('#378add'), 'Húmeda (> 0.65)'),
    ]

    fnc = QgsColorRampShader()
    fnc.setColorRampType(QgsColorRampShader.Discrete)
    fnc.setColorRampItemList(items)
    fnc.setMinimumValue(0.0)
    fnc.setMaximumValue(10.0)

    shader = QgsRasterShader()
    shader.setRasterShaderFunction(fnc)

    renderer = QgsSingleBandPseudoColorRenderer(capa.dataProvider(), 1, shader)
    capa.setRenderer(renderer)
    capa.triggerRepaint()


# Tabla de area y porcentaje por clase UNEP
def tabla_area_clases_unep(ruta_raster, feedback):
    # Mismos cortes que aplicar_estilo_unep (limite superior incluido)
    cortes = [0.05, 0.20, 0.50, 0.65]
    nombres = [' - Hiperárida (< 0.05)', ' - Árida (0.05 - 0.2)',
               ' - Semiárida (0.2 - 0.5)', ' - Subhúmeda seca (0.5 - 0.65)',
               ' - Húmeda (> 0.65)']

    ds = gdal.Open(ruta_raster)
    banda = ds.GetRasterBand(1)
    datos = banda.ReadAsArray().astype('float64')
    nodata = banda.GetNoDataValue()

    # Area de pixel en las unidades del CRS (UTM 13N -> metros)
    gt = ds.GetGeoTransform()
    area_pixel_m2 = abs(gt[1] * gt[5])

    valido = np.isfinite(datos)
    if nodata is not None:
        valido &= (datos != nodata)
    vals = datos[valido]
    ds = None

    clases = np.digitize(vals, cortes, right=True)  # 0..4
    conteo = np.bincount(clases, minlength=len(nombres))
    area_km2 = conteo * area_pixel_m2 / 1e6
    total = area_km2.sum()

    lineas = ["\n-> Área por clase del IA ponderado",
              "{:<30}{:>10}{:>14}{:>9}".format("Clase", "Píxeles", "km²", "%")]
    for n, c, a in zip(nombres, conteo, area_km2):
        lineas.append("{:<30}{:>10,}{:>14,.2f}{:>9.2f}".format(
            n, int(c), a, a / total * 100 if total else 0))
    lineas.append("{:<30}{:>10,}{:>14,.2f}{:>9.2f}".format(
        "TOTAL", int(conteo.sum()), total, 100.0))

    for l in lineas:
        feedback.pushInfo(l)


# Detecta años por nombre de archivo y empareja ETP con PPT
def detectar_pares_fecha(carpeta_etp, carpeta_ppt, feedback):
    patron_anio = re.compile(r'(19|20)\d{2}')

    def escanear(carpeta):
        dic = {}
        for ruta in glob.glob(os.path.join(carpeta, '*.tif')):
            nombre = os.path.basename(ruta)
            match = patron_anio.search(nombre)
            if match:
                dic[int(match.group())] = ruta
            else:
                feedback.pushInfo(
                    "  Advertencia: '{}' no tiene año detectable, se omite.".format(nombre))
        return dic

    dic_etp = escanear(carpeta_etp)
    dic_ppt = escanear(carpeta_ppt)

    anios_etp = set(dic_etp.keys())
    anios_ppt = set(dic_ppt.keys())
    anios_validos = sorted(anios_etp & anios_ppt)

    for anio in sorted(anios_etp - anios_ppt):
        feedback.pushInfo(
            "  Advertencia: ETP {} no tiene PPT correspondiente, se omite.".format(anio))

    for anio in sorted(anios_ppt - anios_etp):
        feedback.pushInfo(
            "  Advertencia: PPT {} no tiene ETP correspondiente, se omite.".format(anio))

    if not anios_validos:
        raise QgsProcessingException(
            "No se encontro ningun par ETP/PPT valido en las carpetas indicadas.")

    return [(anio, dic_etp[anio], dic_ppt[anio]) for anio in anios_validos]


class Indice_Aridez_Completo_Multianio(QgsProcessingAlgorithm):

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterVectorLayer(
            'mascara', 'Mascara de corte (.shp)',
            types=[QgsProcessing.TypeVectorPolygon],
            defaultValue=None))

        self.addParameter(QgsProcessingParameterFile(
            'carpeta_etp', 'Carpeta con rasters de Evapotranspiracion (Evapo_AAAA.tif)',
            behavior=QgsProcessingParameterFile.Folder,
            defaultValue=None))

        self.addParameter(QgsProcessingParameterFile(
            'carpeta_ppt', 'Carpeta con rasters de Precipitacion (PPT_AAAA.tif)',
            behavior=QgsProcessingParameterFile.Folder,
            defaultValue=None))

        self.addParameter(QgsProcessingParameterFile(
            'carpeta_salida', 'Carpeta de salida (aqui se crea IA_generados/)',
            behavior=QgsProcessingParameterFile.Folder,
            defaultValue=None))

    # Pipeline completo para un solo año
    def procesar_fecha(self, ruta_etp, ruta_ppt, mascara_param, anio,
                       carpeta_etp_proc, carpeta_ppt_proc, carpeta_ia,
                       context, model_feedback):

        feedback = QgsProcessingMultiStepFeedback(9, model_feedback)
        outputs = {}

        ruta_etp_final = os.path.join(carpeta_etp_proc, "ETP_final_{}.tif".format(anio))
        ruta_ppt_final = os.path.join(carpeta_ppt_proc, "PPT_final_{}.tif".format(anio))
        ruta_ia_final = os.path.join(carpeta_ia, "IA_{}.tif".format(anio))

        # ---------- ETP ----------
        feedback.pushInfo("[{} | ETP 1/4] Reclasificando ceros como NoData...".format(anio))
        outputs['reclass_etp'] = processing.run('native:reclassifybytable', {
            'CREATION_OPTIONS': None, 'DATA_TYPE': 6, 'INPUT_RASTER': ruta_etp,
            'NODATA_FOR_MISSING': False, 'NO_DATA': -9999, 'RANGE_BOUNDARIES': 2,
            'RASTER_BAND': 1, 'TABLE': ['0', '0', '-9999'],
            'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(1)
        if feedback.isCanceled(): return None

        feedback.pushInfo("[{} | ETP 2/4] Fill NoData (dos pasadas)...".format(anio))
        _etp_fill1 = processing.run('gdal:fillnodata', {
            'BAND': 1, 'CREATION_OPTIONS': None, 'DISTANCE': 30, 'ITERATIONS': 5,
            'EXTRA': None, 'INPUT': outputs['reclass_etp']['OUTPUT'], 'MASK_LAYER': None,
            'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)

        outputs['fill_etp'] = processing.run('gdal:fillnodata', {
            'BAND': 1, 'CREATION_OPTIONS': None, 'DISTANCE': 100, 'ITERATIONS': 3,
            'EXTRA': None, 'INPUT': _etp_fill1['OUTPUT'], 'MASK_LAYER': None,
            'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(2)
        if feedback.isCanceled(): return None

        feedback.pushInfo("[{} | ETP 3/4] Reproyectando (extent fijo, 1000 m)...".format(anio))
        outputs['reproj_etp'] = processing.run('gdal:warpreproject', {
            'CREATION_OPTIONS': None, 'DATA_TYPE': 0, 'EXTRA': None,
            'INPUT': outputs['fill_etp']['OUTPUT'], 'MULTITHREADING': True, 'NODATA': -9999,
            'RESAMPLING': 2, 'SOURCE_CRS': None,
            'TARGET_CRS': 'EPSG:32613',
            'TARGET_EXTENT': None, 'TARGET_EXTENT_CRS': None,
            'TARGET_RESOLUTION': 1000, 'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(3)
        if feedback.isCanceled(): return None

        feedback.pushInfo("[{} | ETP 4/4] Cortando por mascara...".format(anio))
        outputs['final_etp'] = processing.run('gdal:cliprasterbymasklayer', {
            'ALPHA_BAND': False, 'CREATION_OPTIONS': None, 'CROP_TO_CUTLINE': True,
            'DATA_TYPE': 0, 'EXTRA': None, 'INPUT': outputs['reproj_etp']['OUTPUT'],
            'KEEP_RESOLUTION': True, 'MASK': mascara_param, 'MULTITHREADING': True,
            'NODATA': -9999, 'SET_RESOLUTION': False, 'SOURCE_CRS': None,
            'TARGET_CRS': None, 'TARGET_EXTENT': None, 'X_RESOLUTION': None,
            'Y_RESOLUTION': None, 'OUTPUT': ruta_etp_final,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(4)
        feedback.pushInfo("  ETP {} guardado en: {}".format(anio, ruta_etp_final))

        # ---------- PPT ----------
        feedback.pushInfo("[{} | PPT 1/4] Reclasificando ceros como NoData...".format(anio))
        outputs['reclass_ppt'] = processing.run('native:reclassifybytable', {
            'CREATION_OPTIONS': None, 'DATA_TYPE': 6, 'INPUT_RASTER': ruta_ppt,
            'NODATA_FOR_MISSING': False, 'NO_DATA': -9999, 'RANGE_BOUNDARIES': 2,
            'RASTER_BAND': 1, 'TABLE': ['0', '0', '-9999'],
            'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(5)
        if feedback.isCanceled(): return None

        feedback.pushInfo("[{} | PPT 2/4] Fill NoData (dos pasadas)...".format(anio))
        _ppt_fill1 = processing.run('gdal:fillnodata', {
            'BAND': 1, 'CREATION_OPTIONS': None, 'DISTANCE': 30, 'ITERATIONS': 5,
            'EXTRA': None, 'INPUT': outputs['reclass_ppt']['OUTPUT'], 'MASK_LAYER': None,
            'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)

        outputs['fill_ppt'] = processing.run('gdal:fillnodata', {
            'BAND': 1, 'CREATION_OPTIONS': None, 'DISTANCE': 100, 'ITERATIONS': 3,
            'EXTRA': None, 'INPUT': _ppt_fill1['OUTPUT'], 'MASK_LAYER': None,
            'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(6)
        if feedback.isCanceled(): return None

        feedback.pushInfo("[{} | PPT 3/4] Reproyectando (extent fijo, 1000 m)...".format(anio))
        outputs['reproj_ppt'] = processing.run('gdal:warpreproject', {
            'CREATION_OPTIONS': None, 'DATA_TYPE': 0, 'EXTRA': None,
            'INPUT': outputs['fill_ppt']['OUTPUT'], 'MULTITHREADING': True, 'NODATA': -9999,
            'RESAMPLING': 2, 'SOURCE_CRS': None, 'TARGET_CRS': 'EPSG:32613',
            'TARGET_EXTENT': None, 'TARGET_EXTENT_CRS': None,
            'TARGET_RESOLUTION': 1000, 'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(7)
        if feedback.isCanceled(): return None

        feedback.pushInfo("[{} | PPT 4/4] Cortando por mascara...".format(anio))
        outputs['final_ppt'] = processing.run('gdal:cliprasterbymasklayer', {
            'ALPHA_BAND': False, 'CREATION_OPTIONS': None, 'CROP_TO_CUTLINE': True,
            'DATA_TYPE': 0, 'EXTRA': None, 'INPUT': outputs['reproj_ppt']['OUTPUT'],
            'KEEP_RESOLUTION': True, 'MASK': mascara_param, 'MULTITHREADING': True,
            'NODATA': -9999, 'SET_RESOLUTION': False, 'SOURCE_CRS': None,
            'TARGET_CRS': None, 'TARGET_EXTENT': None, 'X_RESOLUTION': None,
            'Y_RESOLUTION': None, 'OUTPUT': ruta_ppt_final,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(8)
        feedback.pushInfo("  PPT {} guardado en: {}".format(anio, ruta_ppt_final))

        # ---------- INDICE DE ARIDEZ ----------
        feedback.pushInfo("[{} | 9/9] Calculando indice de Aridez (PPT/ETP)...".format(anio))
        outputs['ia'] = processing.run('gdal:rastercalculator', {
            'INPUT_A': outputs['final_ppt']['OUTPUT'], 'BAND_A': 1,
            'INPUT_B': outputs['final_etp']['OUTPUT'], 'BAND_B': 1,
            'FORMULA': 'numpy.where(B > 10, numpy.clip(A / B, 0, 10), -9999)',
            'NO_DATA': -9999, 'RTYPE': 5, 'OPTIONS': 'COMPRESS=LZW',
            'CREATION_OPTIONS': None, 'EXTRA': None,
            'OUTPUT': ruta_ia_final,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(9)
        feedback.pushInfo("  IA {} guardado en: {}".format(anio, ruta_ia_final))

        return ruta_ia_final

    def processAlgorithm(self, parameters, context, model_feedback):
        outputs = {}
        results = {}

        carpeta_etp    = self.parameterAsFile(parameters, 'carpeta_etp', context)
        carpeta_ppt    = self.parameterAsFile(parameters, 'carpeta_ppt', context)
        carpeta_salida = self.parameterAsFile(parameters, 'carpeta_salida', context)
        capa_mascara   = self.parameterAsVectorLayer(parameters, 'mascara', context)

        if not capa_mascara:
            raise QgsProcessingException("No se pudo cargar la mascara.")
        if not carpeta_etp or not os.path.isdir(carpeta_etp):
            raise QgsProcessingException("La carpeta de ETP no es valida.")
        if not carpeta_ppt or not os.path.isdir(carpeta_ppt):
            raise QgsProcessingException("La carpeta de PPT no es valida.")
        if not carpeta_salida or not os.path.isdir(carpeta_salida):
            raise QgsProcessingException("La carpeta de salida no es valida.")

        carpeta_etp_proc = os.path.join(carpeta_salida, "ETP_procesado")
        carpeta_ppt_proc = os.path.join(carpeta_salida, "PPT_procesado")
        carpeta_ia = os.path.join(carpeta_salida, "IA_generados")

        os.makedirs(carpeta_etp_proc, exist_ok=True)
        os.makedirs(carpeta_ppt_proc, exist_ok=True)
        os.makedirs(carpeta_ia, exist_ok=True)

        pares = detectar_pares_fecha(carpeta_etp, carpeta_ppt, model_feedback)

        model_feedback.pushInfo("\nAños detectados ({} en total): {}".format(
            len(pares), [p[0] for p in pares]))

        rutas_ia = []
        for anio, ruta_etp, ruta_ppt in pares:
            model_feedback.pushInfo("\n -> Procesando año {} ".format(anio))

            ruta_ia = self.procesar_fecha(
                ruta_etp, ruta_ppt, parameters['mascara'], anio,
                carpeta_etp_proc, carpeta_ppt_proc, carpeta_ia,
                context, model_feedback)

            if ruta_ia:
                rutas_ia.append(ruta_ia)

                capa_ia_anio = QgsRasterLayer(ruta_ia, "IA_{}".format(anio))
                if capa_ia_anio.isValid():
                    aplicar_estilo_unep(capa_ia_anio)
                    QgsProject.instance().addMapLayer(capa_ia_anio)
                    model_feedback.pushInfo("  Capa IA_{} cargada en QGIS con estilo UNEP.".format(anio))

        if not rutas_ia:
            raise QgsProcessingException("Ningun año se proceso correctamente.")

        # Promedio simple (Cell Statistics) de todos los años
        anio_min, anio_max = pares[0][0], pares[-1][0]
        ruta_ponderada = os.path.join(
            carpeta_salida, "IA_ponderada_{}_{}.tif".format(anio_min, anio_max))

        model_feedback.pushInfo(
            "\n -> IA ponderado {}-{} (promedio de {} años) ".format(
                anio_min, anio_max, len(rutas_ia)))

        outputs['ia_ponderada'] = processing.run('native:cellstatistics', {
            'INPUT': rutas_ia,
            'STATISTIC': 2,          # Media
            'IGNORE_NODATA': True,
            'REFERENCE_LAYER': rutas_ia[0],
            'OUTPUT_NODATA_VALUE': -9999,
            'OUTPUT': ruta_ponderada,
        }, context=context, feedback=model_feedback, is_child_algorithm=True)

        model_feedback.pushInfo("  IA ponderado guardado en: {}".format(ruta_ponderada))

        capa_final = QgsRasterLayer(ruta_ponderada, "IA_Ponderada_{}_{}".format(anio_min, anio_max))
        if capa_final.isValid():
            aplicar_estilo_unep(capa_final)
            QgsProject.instance().addMapLayer(capa_final)
            model_feedback.pushInfo("  Capa IA ponderada cargada en QGIS con estilo UNEP.")

        # Tabla de área y porcentaje por clase
        tabla_area_clases_unep(ruta_ponderada, model_feedback)

        results['OUTPUT_PONDERADA'] = ruta_ponderada
        results['IA_GENERADOS_DIR'] = carpeta_ia
        return results

    def name(self):
        return 'Indice_Aridez_calculo_anual'

    def displayName(self):
        return 'indice de Aridez Anual (ETP + PPT + IA ponderado)'

    def group(self):
        return 'Indice_Aridez'

    def groupId(self):
        return 'Indice_Aridez'

    def createInstance(self):
        return self.__class__()