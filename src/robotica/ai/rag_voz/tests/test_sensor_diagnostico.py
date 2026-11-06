import unittest

import probar_sensor as ps


class FakeDog:
    def __init__(self, lecturas):
        self.lecturas = list(lecturas)

    def read_distance(self):
        return self.lecturas.pop(0) if self.lecturas else -1


class TestResumen(unittest.TestCase):
    def test_cuenta_validas_e_invalidas(self):
        r = ps.resumen([50.0, 0, -1, None, 60.0, 55.0])
        self.assertEqual((r["total"], r["validas"], r["invalidas"]), (6, 3, 3))
        self.assertEqual((r["min"], r["max"], r["mediana"]), (50.0, 60.0, 55.0))

    def test_distingue_menos_uno_de_cero_y_none(self):
        r = ps.resumen([-1, -1, 0, None, 30.0])
        self.assertEqual((r["menos_uno"], r["cero_o_none"], r["validas"]), (2, 2, 1))

    def test_linea_legible(self):
        self.assertIn("1/5 válidas (20 %)", ps.linea("x", ps.resumen([-1, -1, 0, None, 30.0])))

    def test_cuenta_cada_valor_invalido(self):
        r = ps.resumen([-1, -2, -2, 0, None, 30.0])
        self.assertEqual(r["invalidos_por_valor"], {-1: 1, -2: 2, 0: 1, None: 1})

    def test_todas_invalidas(self):
        r = ps.resumen([0, -1, None])
        self.assertEqual((r["validas"], r["mediana"]), (0, None))

    def test_medir_lee_el_sensor_durante_el_tiempo_dado(self):
        t = [0.0]
        lecturas = ps.medir(FakeDog([10, 20, 30, 40, 50]), segundos=0.5, intervalo=0.1,
                            reloj=lambda: t[0], dormir=lambda s: t.__setitem__(0, t[0] + s))
        self.assertEqual(lecturas, [10, 20, 30, 40, 50])


if __name__ == "__main__":
    unittest.main()