"""Pruebas unitarias automatizadas para el back-end GNSS (RF-01 a RF-08)."""

import os
import shutil
import sys
import tempfile
import unittest
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# pylint: disable=wrong-import-position
from procesador_gnss import ParametrosAnalisis, ProcesadorGNSS


class TestProcesadorGNSS(unittest.TestCase):
    """Verifica carga, limpieza, métricas globales y diagnóstico de receptores."""

    def setUp(self):
        """Inicializa una instancia limpia del procesador y un directorio temporal."""
        self.procesador = ProcesadorGNSS()
        self.params = ParametrosAnalisis(
            umbral_hdop=3.0,
            umbral_error=10.0,
            umbral_satelites=6,
            ventana_movil=5,
        )
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        """Elimina el directorio temporal al finalizar cada prueba."""
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _crear_csv_temporal(self, filas: list[dict], nombre: str = "test_gnss.csv") -> str:
        """Genera un archivo CSV temporal a partir de una lista de diccionarios."""
        ruta = os.path.join(self.temp_dir, nombre)
        pd.DataFrame(filas).to_csv(ruta, index=False)
        return ruta

    @staticmethod
    def _generar_semana_normal(receptor: str = "R01", n_reg: int = 1008) -> list[dict]:
        """Genera una serie semanal nominal sin anomalías para un receptor."""
        timestamps = pd.date_range("2026-11-02 00:00:00", periods=n_reg, freq="10min")
        return [
            {
                "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
                "receptor": receptor,
                "satelites": 11,
                "hdop": 1.1,
                "error_m": 2.0,
                "estado": "FIX_3D",
            }
            for ts in timestamps
        ]

    def test_rf01_carga_csv_columnas_invalidas(self):
        """RF-01 / RNF-04: Rechaza archivos CSV a los que les faltan columnas obligatorias."""
        ruta = self._crear_csv_temporal([{"timestamp": "2026-11-02 00:00:00", "receptor": "R01"}])
        with self.assertRaises(ValueError):
            self.procesador.cargar_csv(ruta)

    def test_rf02_limpieza_duplicados_y_valores_negativos(self):
        """RF-02: Elimina filas duplicadas y convierte error_m negativo a NaN."""
        filas = self._generar_semana_normal("R09", n_reg=1008)
        filas.append(filas[0].copy())
        filas[10]["error_m"] = -5.4

        ruta = self._crear_csv_temporal(filas)
        self.procesador.cargar_csv(ruta)
        self.procesador.analizar(self.params)

        rep = self.procesador.reporte_limpieza
        self.assertEqual(rep["total_inicial"], 1009)
        self.assertEqual(rep["duplicados_eliminados"], 1)
        self.assertEqual(rep["invalidos_corregidos"], 1)
        self.assertEqual(rep["total_valido"], 1008)
        self.assertTrue(np.isnan(self.procesador.df_limpio.loc[10, "error_m"]))
        self.assertTrue(any("mediciones inválidas" in d for d in self.procesador.diagnosticos))

    def test_rf03_manejo_sin_fix_con_campos_vacios(self):
        """RF-03: Procesa registros SIN_FIX con hdop/error_m nulos y calcula % sin fix."""
        filas = self._generar_semana_normal("R06", n_reg=1008)
        for i in range(30):
            filas[i]["satelites"] = 2
            filas[i]["hdop"] = np.nan
            filas[i]["error_m"] = np.nan
            filas[i]["estado"] = "SIN_FIX"

        ruta = self._crear_csv_temporal(filas)
        self.procesador.cargar_csv(ruta)
        self.procesador.analizar(self.params)

        resumen = self.procesador.resumen_receptores[0]
        self.assertAlmostEqual(resumen["pct_sin_fix"], 3.0, places=1)
        self.assertEqual(resumen["estado"], "Crítico")

    def test_rf04_y_rf06_promedio_movil_y_mapeo_estados(self):
        """RF-04 / RF-06: Calcula suavizado por ventana móvil y codifica estados GNSS."""
        filas = self._generar_semana_normal("R01", n_reg=10)
        filas[0]["estado"] = "SIN_FIX"
        filas[1]["estado"] = "FIX_2D"
        filas[2]["estado"] = "FIX_3D"

        ruta = self._crear_csv_temporal(filas)
        self.procesador.cargar_csv(ruta)
        df_rec = self.procesador.obtener_datos_receptor("R01", ventana_movil=3)

        self.assertIn("hdop_suavizado", df_rec.columns)
        self.assertIn("error_suavizado", df_rec.columns)
        self.assertIn("satelites_suavizado", df_rec.columns)
        self.assertEqual(list(df_rec["estado_num"].iloc[:3]), [0, 1, 2])

    def test_rf07_deteccion_obstruccion_progresiva_y_faltantes(self):
        """RF-07: Detecta obstrucción progresiva (R03) y ausencia de reportes (R02)."""
        filas_r02 = self._generar_semana_normal("R02", n_reg=950)
        filas_r03 = self._generar_semana_normal("R03", n_reg=1008)
        for i in range(672, 1008):
            filas_r03[i]["hdop"] = 3.8
            filas_r03[i]["satelites"] = 5

        ruta = self._crear_csv_temporal(filas_r02 + filas_r03)
        self.procesador.cargar_csv(ruta)
        self.procesador.analizar(self.params)

        diag_texto = " | ".join(self.procesador.diagnosticos)
        self.assertIn("R02: ausencia de reportes (58 registros faltantes)", diag_texto)
        self.assertIn("R03: obstrucción progresiva", diag_texto)

    def test_rf08_calidad_global_y_clasificacion_estados(self):
        """RF-08: Calcula indicadores globales de red y clasifica Normal/Alerta/Crítico."""
        filas_normal = self._generar_semana_normal("R01", n_reg=1008)
        filas_critico = self._generar_semana_normal("R08", n_reg=1008)
        for fila in filas_critico:
            fila["hdop"] = 4.5

        ruta = self._crear_csv_temporal(filas_normal + filas_critico)
        self.procesador.cargar_csv(ruta)
        self.procesador.analizar(self.params)
        cal = self.procesador.calcular_calidad_global(self.params)

        self.assertAlmostEqual(cal["disponibilidad"], 100.0, places=1)
        self.assertAlmostEqual(cal["pct_hdop_alto"], 50.0, places=1)
        self.assertEqual(cal["normal"], 1)
        self.assertEqual(cal["critico"], 1)


if __name__ == "__main__":
    unittest.main()
