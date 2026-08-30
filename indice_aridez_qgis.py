"""
Indice_Aridez_calculo_anual
Grupo : Indice_Aridez
QGIS  : 3.x

Entradas:
  - Carpeta con rasters ETP     (Evapo_AAAA.tif, uno por año)
  - Carpeta con rasters PPT     (PPT_AAAA.tif, uno por año)
  - Mascara de corte (.shp)     la misma para todos los años
  - Carpeta de salida           (aqui se crean las 3 subcarpetas de IA, PPT recortado y Evapo recortado)

Este codigo:
  1. Detecta automaticamente los años disponibles leyendo los nombres
     de archivo en ambas carpetas (regex de 4 digitos, 19xx/20xx).
  2. Empareja ETP/PPT por año; los años sin par en ambas carpetas se
     reportan como advertencia y se omiten (no truena el proceso).
  3. Por cada año valido corre el pipeline (reclasificar ceros ->
     fill nodata x2 -> reproyectar a 1000 m (UTM 13N) -> cortar por
     mascara -> IA = PPT/ETP), guardando en disco tanto el ETP/PPT
     ya procesados como el IA de ese año.
  4. Al final calcula el promedio simple de todos los IA_<año>.tif
     (native:cellstatistics, media) y lo guarda como
     IA_ponderada_<año_min>_<año_max>.tif en la carpeta de salida.
 
Salidas en disco (dentro de <carpeta_salida>):
  - ETP_procesado/ETP_final_<año>.tif   → ETP filtrado, reproyectado y cortado
  - PPT_procesado/PPT_final_<año>.tif   → PPT filtrado, reproyectado y cortado
  - IA_generados/IA_<año>.tif           → indice de Aridez de cada año
  - IA_ponderada_<año_min>_<año_max>.tif → promedio de todos los años
"""

# Importamos librerias estandar del sistema operativo y manejo de archivos
import os
import re
import glob
from PyQt5.QtGui import QColor

# Importamos las clases base de QGIS para construir algoritmos de procesamiento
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

# Funcion de estilo para mapas de aridez
def aplicar_estilo_unep(capa):
    # Definimos los 5 rangos exactos de la UNEP con sus colores en HEX
    items = [
        QgsColorRampShader.ColorRampItem(0.05, QColor('#c94b1a'), 'Hiperárida (< 0.05)'),
        QgsColorRampShader.ColorRampItem(0.20, QColor('#ef9f27'), 'Árida (0.05 - 0.2)'),
        QgsColorRampShader.ColorRampItem(0.50, QColor('#fad170'), 'Semiárida (0.2 - 0.5)'),
        QgsColorRampShader.ColorRampItem(0.65, QColor('#5dcaa5'), 'Subhúmeda seca (0.5 - 0.65)'),
        QgsColorRampShader.ColorRampItem(10.0, QColor('#378add'), 'Húmeda (> 0.65)'),
    ]

    # Configuramos el sombreador en modo Discreto
    fnc = QgsColorRampShader()
    fnc.setColorRampType(QgsColorRampShader.Discrete)
    fnc.setColorRampItemList(items)

    fnc.setMinimumValue(0.0)
    fnc.setMaximumValue(10.0)

    shader = QgsRasterShader()
    shader.setRasterShaderFunction(fnc)

    # Aplicamos el renderizador a la capa
    renderer = QgsSingleBandPseudoColorRenderer(capa.dataProvider(), 1, shader)
    capa.setRenderer(renderer)
    capa.triggerRepaint()

# Funcion auxiliar que escanea carpetas, detecta años por el nombre del archivo y empareja ETP con PPT
def detectar_pares_fecha(carpeta_etp, carpeta_ppt, feedback):
    # Expresion regular para encontrar 4 digitos que comiencen con 19 o 20 (ej. 1958, 2020)
    patron_anio = re.compile(r'(19|20)\d{2}')

    # Subfuncion para leer una carpeta y extraer los años de los nombres de archivo .tif
    def escanear(carpeta):
        dic = {}
        # Glob busca todos los archivos que terminen en .tif dentro de la carpeta
        for ruta in glob.glob(os.path.join(carpeta, '*.tif')):
            nombre = os.path.basename(ruta)
            match = patron_anio.search(nombre)
            # Si encuentra un año valido, lo guarda en el diccionario con su ruta absoluta
            if match:
                dic[int(match.group())] = ruta
            else:
                # Si hay un .tif sin año, avisa al usuario sin detener el proceso
                feedback.pushInfo(
                    "  Advertencia: '{}' no tiene año detectable, se omite.".format(nombre))
        return dic

    # Escaneamos ambas carpetas de forma independiente
    dic_etp = escanear(carpeta_etp)
    dic_ppt = escanear(carpeta_ppt)

    # Convertimos las llaves (años) en conjuntos (sets) para usar operaciones matematicas de conjuntos
    anios_etp = set(dic_etp.keys())
    anios_ppt = set(dic_ppt.keys())
    
    # Interseccion de conjuntos: solo nos quedamos con los años que existen en ambas carpetas
    anios_validos = sorted(anios_etp & anios_ppt)

    # Reportamos años huerfanos en ETP (existen en ETP pero no en PPT)
    for anio in sorted(anios_etp - anios_ppt):
        feedback.pushInfo(
            "  Advertencia: ETP {} no tiene PPT correspondiente, se omite.".format(anio))
            
    # Reportamos años huerfanos en PPT (existen en PPT pero no en ETP)
    for anio in sorted(anios_ppt - anios_etp):
        feedback.pushInfo(
            "  Advertencia: PPT {} no tiene ETP correspondiente, se omite.".format(anio))

    # Si despues de cruzar datos no hay pares validos, lanzamos un error que detiene el algoritmo
    if not anios_validos:
        raise QgsProcessingException(
            "No se encontro ningun par ETP/PPT valido en las carpetas indicadas.")

    # Retornamos una lista de tuplas: (Año, Ruta del ETP de ese año, Ruta del PPT de ese año)
    return [(anio, dic_etp[anio], dic_ppt[anio]) for anio in anios_validos]


# Declaracion principal de la clase del algoritmo de procesamiento
class Indice_Aridez_Completo_Multianio(QgsProcessingAlgorithm):

    # Definimos la interfaz grafica del algoritmo (los parametros que el usuario llena)
    def initAlgorithm(self, config=None):
        # Capa vectorial que servira como limite de corte
        self.addParameter(QgsProcessingParameterVectorLayer(
            'mascara', 'Mascara de corte (.shp)',
            types=[QgsProcessing.TypeVectorPolygon],
            defaultValue=None))

        # Directorio de entrada para Evapotranspiracion
        self.addParameter(QgsProcessingParameterFile(
            'carpeta_etp', 'Carpeta con rasters de Evapotranspiracion (Evapo_AAAA.tif)',
            behavior=QgsProcessingParameterFile.Folder,
            defaultValue=None))

        # Directorio de entrada para Precipitacion
        self.addParameter(QgsProcessingParameterFile(
            'carpeta_ppt', 'Carpeta con rasters de Precipitacion (PPT_AAAA.tif)',
            behavior=QgsProcessingParameterFile.Folder,
            defaultValue=None))

        # Directorio raiz donde se crearan las subcarpetas de resultados
        self.addParameter(QgsProcessingParameterFile(
            'carpeta_salida', 'Carpeta de salida (aqui se crea IA_generados/)',
            behavior=QgsProcessingParameterFile.Folder,
            defaultValue=None))


    # Funcion de procesamiento por año, corre todo el flujo para un solo año
    def procesar_fecha(self, ruta_etp, ruta_ppt, mascara_param, anio,
                        carpeta_etp_proc, carpeta_ppt_proc, carpeta_ia,
                        context, model_feedback):
                          
        # Inicializamos un feedback dividido en 9 pasos para la barra de progreso
        feedback = QgsProcessingMultiStepFeedback(9, model_feedback)
        outputs = {}
        
        # Definimos las rutas exactas donde se guardaran los archivos finales de este año
        ruta_etp_final = os.path.join(carpeta_etp_proc, "ETP_final_{}.tif".format(anio))
        ruta_ppt_final = os.path.join(carpeta_ppt_proc, "PPT_final_{}.tif".format(anio))
        ruta_ia_final = os.path.join(carpeta_ia, "IA_{}.tif".format(anio))

        # PROCESAMIENTO ETP
        # - Convertir valores 0 a NoData (-9999) para evitar sesgos en el calculo
        feedback.pushInfo("[{} | ETP 1/4] Reclasificando ceros como NoData...".format(anio))
        outputs['reclass_etp'] = processing.run('native:reclassifybytable', {
            'CREATION_OPTIONS': None, 'DATA_TYPE': 6, 'INPUT_RASTER': ruta_etp,
            'NODATA_FOR_MISSING': False, 'NO_DATA': -9999, 'RANGE_BOUNDARIES': 2,
            'RASTER_BAND': 1, 'TABLE': ['0', '0', '-9999'],
            'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(1)
        if feedback.isCanceled(): return None

        # - Rellenar huecos (NoData) mediante interpolacion en dos pasadas (radios 30 y 100)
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

        # - Reproyectar a UTM Zona 13N (EPSG:32613) y estandarizar resolucion a 1000m
        feedback.pushInfo("[{} | ETP 3/4] Reproyectando (extent fijo, 1000 m)...".format(anio))
        outputs['reproj_etp'] = processing.run('gdal:warpreproject', {
            'CREATION_OPTIONS': None, 'DATA_TYPE': 0, 'EXTRA': None,
            'INPUT': outputs['fill_etp']['OUTPUT'], 'MULTITHREADING': True, 'NODATA': -9999,
            'RESAMPLING': 2, 'SOURCE_CRS': None, 
            'TARGET_CRS': 'EPSG:32613',  # UTM zona 13N forzado (Sinaloa, en metros)
            'TARGET_EXTENT': None, 'TARGET_EXTENT_CRS': None,
            'TARGET_RESOLUTION': 1000, 'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(3)
        if feedback.isCanceled(): return None

        # - Cortar el raster a la forma exacta de la mascara vectorial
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

        # PROCESAMIENTO PPT (Se repite la misma logica exacta que en ETP)
        # - Reclasificar PPT
        feedback.pushInfo("[{} | PPT 1/4] Reclasificando ceros como NoData...".format(anio))
        outputs['reclass_ppt'] = processing.run('native:reclassifybytable', {
            'CREATION_OPTIONS': None, 'DATA_TYPE': 6, 'INPUT_RASTER': ruta_ppt,
            'NODATA_FOR_MISSING': False, 'NO_DATA': -9999, 'RANGE_BOUNDARIES': 2,
            'RASTER_BAND': 1, 'TABLE': ['0', '0', '-9999'],
            'OUTPUT': QgsProcessing.TEMPORARY_OUTPUT,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(5)
        if feedback.isCanceled(): return None

        # - Rellenar huecos en PPT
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

        # - Reproyectar PPT a UTM 13N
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

        # - Cortar PPT con mascara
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

        # CALCULO DEL INDICE DE ARIDEZ
        # - Realizamos la division matematica PPT / ETP
        feedback.pushInfo("[{} | 9/9] Calculando indice de Aridez (PPT/ETP)...".format(anio))
        outputs['ia'] = processing.run('gdal:rastercalculator', {
            'INPUT_A': outputs['final_ppt']['OUTPUT'], 'BAND_A': 1,
            'INPUT_B': outputs['final_etp']['OUTPUT'], 'BAND_B': 1,
            # Formula de seguridad: Si ETP (B) es mayor a 10, divide y limita el IA entre 0 y 10. Si no, asigna NoData.
            # Esto previene errores de desbordamiento (valores infinitos) si algun pixel de ETP queda cercano a cero.
            'FORMULA': 'numpy.where(B > 10, numpy.clip(A / B, 0, 10), -9999)',
            'NO_DATA': -9999, 'RTYPE': 5, 'OPTIONS': 'COMPRESS=LZW',
            'CREATION_OPTIONS': None, 'EXTRA': None,
            'OUTPUT': ruta_ia_final,
        }, context=context, feedback=feedback, is_child_algorithm=True)
        feedback.setCurrentStep(9)
        feedback.pushInfo("  IA {} guardado en: {}".format(anio, ruta_ia_final))

        # Retorna la ruta del archivo IA final de este año para guardarla en la lista global
        return ruta_ia_final


    # Funcion principal que QGIS ejecuta al iniciar el algoritmo
    def processAlgorithm(self, parameters, context, model_feedback):
        outputs = {}
        results = {}

        # Recuperamos los valores introducidos por el usuario en la interfaz grafica
        carpeta_etp    = self.parameterAsFile(parameters, 'carpeta_etp', context)
        carpeta_ppt    = self.parameterAsFile(parameters, 'carpeta_ppt', context)
        carpeta_salida = self.parameterAsFile(parameters, 'carpeta_salida', context)
        capa_mascara   = self.parameterAsVectorLayer(parameters, 'mascara', context)

        # Validaciones de seguridad: verificamos que existan las entradas criticas
        if not capa_mascara:
            raise QgsProcessingException("No se pudo cargar la mascara.")
        if not carpeta_etp or not os.path.isdir(carpeta_etp):
            raise QgsProcessingException("La carpeta de ETP no es valida.")
        if not carpeta_ppt or not os.path.isdir(carpeta_ppt):
            raise QgsProcessingException("La carpeta de PPT no es valida.")
        if not carpeta_salida or not os.path.isdir(carpeta_salida):
            raise QgsProcessingException("La carpeta de salida no es valida.")

        # Definimos y creamos la estructura de carpetas fisicas en el disco duro
        carpeta_etp_proc = os.path.join(carpeta_salida, "ETP_procesado")
        carpeta_ppt_proc = os.path.join(carpeta_salida, "PPT_procesado")
        carpeta_ia = os.path.join(carpeta_salida, "IA_generados")
        
        # exist_ok=True previene que el codigo falle si la carpeta ya existe de una corrida anterior
        os.makedirs(carpeta_etp_proc, exist_ok=True)
        os.makedirs(carpeta_ppt_proc, exist_ok=True)
        os.makedirs(carpeta_ia, exist_ok=True)

        # Invocamos la funcion auxiliar para detectar que años vamos a procesar
        pares = detectar_pares_fecha(carpeta_etp, carpeta_ppt, model_feedback)
        
        model_feedback.pushInfo("\nAños detectados ({} en total): {}".format(
            len(pares), [p[0] for p in pares]))

        rutas_ia = []
        # Bucle principal: Itera sobre cada año valido encontrado y ejecuta el motor
        for anio, ruta_etp, ruta_ppt in pares:
            model_feedback.pushInfo("\n -> Procesando año {} ".format(anio))
            
            # Llamamos al pipeline individual de 9 pasos
            ruta_ia = self.procesar_fecha(
                ruta_etp, ruta_ppt, parameters['mascara'], anio,
                carpeta_etp_proc, carpeta_ppt_proc, carpeta_ia,
                context, model_feedback)
                
            # Si el proceso fue exitoso, guardamos la ruta del IA generado
            if ruta_ia:
                rutas_ia.append(ruta_ia)
                
                # Carga de la capa individual del año a QGIS con el estilo UNEP aplicado
                capa_ia_anio = QgsRasterLayer(ruta_ia, "IA_{}".format(anio))
                if capa_ia_anio.isValid():
                    aplicar_estilo_unep(capa_ia_anio)
                    QgsProject.instance().addMapLayer(capa_ia_anio)
                    model_feedback.pushInfo("  Capa IA_{} cargada en QGIS con estilo UNEP.".format(anio))

        # Si por alguna razon el bucle termina sin generar nada, detenemos el proceso
        if not rutas_ia:
            raise QgsProcessingException("Ningun año se proceso correctamente.")

        # Calculo del Promedio simple (Cell Statistics) de todos los años
        # Extraemos el año menor y el año mayor para el nombre del archivo final
        anio_min, anio_max = pares[0][0], pares[-1][0]
        ruta_ponderada = os.path.join(
            carpeta_salida, "IA_ponderada_{}_{}.tif".format(anio_min, anio_max))

        model_feedback.pushInfo(
            "\n -> IA ponderado {}-{} (promedio de {} años) ".format(
                anio_min, anio_max, len(rutas_ia)))

        # native:cellstatistics toma todos los rasters de rutas_ia y calcula el pixel por pixel
        outputs['ia_ponderada'] = processing.run('native:cellstatistics', {
            'INPUT': rutas_ia,
            'STATISTIC': 2,          # El valor '2' en este algoritmo corresponde a la Media (Mean)
            'IGNORE_NODATA': True,   # Los pixeles sin datos en algunos años no afectan el promedio de los demas
            'REFERENCE_LAYER': rutas_ia[0],
            'OUTPUT_NODATA_VALUE': -9999,
            'OUTPUT': ruta_ponderada,
        }, context=context, feedback=model_feedback, is_child_algorithm=True)

        model_feedback.pushInfo("  IA ponderado guardado en: {}".format(ruta_ponderada))

        # MANEJO DE VISTA EN QGIS DE LA CAPA PONDERADA
        # Cargamos el resultado ponderado como una capa activa dentro del proyecto de QGIS
        capa_final = QgsRasterLayer(ruta_ponderada, "IA_Ponderada_{}_{}".format(anio_min, anio_max))
        if capa_final.isValid():
            # Aplicamos estilo UNEP programado en Python
            aplicar_estilo_unep(capa_final)
            # Instruimos a QGIS para que agregue la capa al panel de control
            QgsProject.instance().addMapLayer(capa_final)
            model_feedback.pushInfo("  Capa IA ponderada cargada en QGIS con estilo UNEP.")

        # Devolvemos los resultados esperados por el framework de procesamiento
        results['OUTPUT_PONDERADA'] = ruta_ponderada
        results['IA_GENERADOS_DIR'] = carpeta_ia
        return results


    # METADATOS DEL ALGORITMO
    # Identificador unico e interno del algoritmo
    def name(self):
        return 'Indice_Aridez_calculo_anual'

    # Nombre legible que aparecera en la caja de herramientas de QGIS
    def displayName(self):
        return 'indice de Aridez Anual (ETP + PPT + IA ponderado)'

    # Nombre del grupo donde se alojara en la caja de herramientas
    def group(self):
        return 'Indice_Aridez'

    # ID interno del grupo
    def groupId(self):
        return 'Indice_Aridez'

    # Instancia constructora requerida por QGIS
    def createInstance(self):
        return self.__class__()