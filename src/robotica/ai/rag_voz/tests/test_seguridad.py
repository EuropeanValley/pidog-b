import unittest

from robot_voz import seguridad


class TestSeguridad(unittest.TestCase):
    """Mismos casos que la plantilla (minimum_obstacle_cm=25)."""

    def permitido(self, **kw):
        base = dict(emergency_stop=False, network_connected=True, obstacle_cm=100.0, minimum_obstacle_cm=25.0)
        base.update(kw)
        return seguridad.movement_allowed(**base)

    def test_permite(self):
        self.assertTrue(self.permitido(obstacle_cm=100))
        self.assertTrue(self.permitido(obstacle_cm=26))

    def test_deniega(self):
        for kw in (dict(obstacle_cm=25), dict(obstacle_cm=0), dict(obstacle_cm=None),
                   dict(emergency_stop=True), dict(network_connected=False)):
            self.assertFalse(self.permitido(**kw), kw)

    def test_minimo_negativo(self):
        with self.assertRaises(ValueError):
            self.permitido(minimum_obstacle_cm=-1)


if __name__ == "__main__":
    unittest.main()
