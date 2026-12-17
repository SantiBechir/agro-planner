from django.urls import reverse

from core import unidades
from core.models import AsignacionLoteSlot, Costo, Lote, Planificacion, SlotSiembra, TipoCosto
from core.services.reporte_planificacion import construir_reporte
from .service_support import ServiceTestCase


def _pares(diccionario):
    return {"pares": [[list(k) if isinstance(k, tuple) else k, v] for k, v in diccionario.items()]}


class ReportePlanificacionTest(ServiceTestCase):
    """Un lote de 10 ha con TRIGO en C1 (slot T2) y BARBECHO en T1."""

    def setUp(self):
        self.slot1 = SlotSiembra.objects.create(codigo="T1", orden=1, campania=self.campania)
        self.slot2 = SlotSiembra.objects.create(codigo="T2", orden=2, campania=self.campania)
        self.barbecho = self.cultivo.__class__.objects.create(
            codigo="BARBECHO", nombre="Barbecho", duracion_dias=0, siembra_inicio=1, siembra_fin=365,
        )
        parametros = {
            "c": ["C1"], "j": ["J1"], "i": ["BARBECHO", "TRIGO"], "t": ["T1", "T2"],
            "ha": {"J1": 10.0},
            "tc_dict": {"C1": ["T1", "T2"]},
            "fsp_dict": _pares({("TRIGO", "C1"): 200.0}),
            "sc_dict": _pares({("TRIGO", "C1"): 300.0}),
            "hc_dict": _pares({("TRIGO", "C1"): 50.0}),
            "frc_dict": _pares({("TRIGO", "J1", "C1"): 100.0}),
            "vr_dict": _pares({("TRIGO", "J1", "C1"): 0.1}),
            "tf_dict": _pares({"TRIGO": 0.05}),
            "scp_dict": _pares({"TRIGO": 0.5}),
            "cp_dict": _pares({("TRIGO", "C1"): 4.0}),
            "st_dict": _pares({"TRIGO": 0.2}),
            "cst_dict": _pares({("TRIGO", "C1"): 5.0}),
            "clt_dict": _pares({("TRIGO", "C1"): 10.0}),
        }
        parametros["ha"] = {"pares": [["J1", 10.0]]}
        parametros["tc_dict"] = {"pares": [["C1", ["T1", "T2"]]]}
        self.plan = Planificacion.objects.create(
            nombre="Plan", usuario=self.editor, estado=Planificacion.Estado.COMPLETADO, ilu=120, profit=0,
            datos_entrada={
                "version": 1, "parametros": parametros,
                "etiquetas": {
                    "campanias": [{"id": self.campania.pk, "codigo": "C1", "fecha_inicio": "2025-06-01"}],
                    "cultivos": [
                        {"id": self.cultivo.pk, "codigo": "TRIGO", "nombre": "Trigo", "barbecho": False},
                        {"id": self.barbecho.pk, "codigo": "BARBECHO", "nombre": "Barbecho", "barbecho": True},
                    ],
                    "lotes": [{"id": self.lote.pk, "codigo": "J1", "nombre": "Lote 1", "superficie_ha": 10.0}],
                    "slots": [{"id": self.slot1.pk, "codigo": "T1"}, {"id": self.slot2.pk, "codigo": "T2"}],
                },
            },
        )
        AsignacionLoteSlot.objects.create(planificacion=self.plan, lote=self.lote, cultivo=self.barbecho,
                                          slot=self.slot1, rendimiento=0)
        # 40 t en 10 ha → 4 t/ha
        AsignacionLoteSlot.objects.create(planificacion=self.plan, lote=self.lote, cultivo=self.cultivo,
                                          slot=self.slot2, rendimiento=40)

    def test_indicadores_replican_v51(self):
        reporte = construir_reporte(self.plan)
        resumen = reporte["resumen"]
        # Ingreso: 200 USD/t × 40 t
        self.assertAlmostEqual(resumen["ingreso"], 8000)
        egresos = resumen["egresos"]
        self.assertAlmostEqual(egresos["siembra"], 3000)          # 300 × 10 ha
        self.assertAlmostEqual(egresos["cosecha"], 500)           # 50 × 10 ha
        self.assertAlmostEqual(egresos["arrendamiento"], 1800)    # 100 × 10 + 200 × 0,1 × 40
        self.assertAlmostEqual(egresos["comercializacion"], 400)  # 0,05 × 200 × 40
        self.assertAlmostEqual(egresos["acondicionamiento"], 80)  # 0,5 × 4 × 40
        self.assertAlmostEqual(egresos["flete"], 440)             # (0,2 × 5 + 10) × 40
        self.assertAlmostEqual(resumen["egreso_total"], 6220)
        self.assertAlmostEqual(resumen["margen"], 1780)
        self.assertAlmostEqual(resumen["inversion"], 4800)
        self.assertAlmostEqual(resumen["rentabilidad"], 1780 / 4800)
        self.assertAlmostEqual(resumen["rotacion_inversion"], 8000 / 4800)
        self.assertAlmostEqual(resumen["productividad"], 8000 / 6220)
        self.assertAlmostEqual(resumen["ha_sembradas"], 10)  # el barbecho no cuenta
        self.assertEqual(len(reporte["indicadores_campania"]), 1)

        fila = reporte["cultivos"][0]
        self.assertEqual(fila["cultivo"], "Trigo")
        self.assertAlmostEqual(fila["rinde"], 4)
        self.assertAlmostEqual(fila["ingreso_ha"], 800)
        self.assertAlmostEqual(fila["margen_bruto_ha"], 800 - (300 + 50 + 40 + 8 + 44))
        self.assertAlmostEqual(fila["margen_con_arrendamiento_ha"], 800 - 442 - 180)
        # RI = (300 + 50) / (200 × 0,95 − (0,5 × 4 + 0,2 × 5 + 10))
        self.assertAlmostEqual(fila["rendimiento_indiferencia"], 350 / 177)
        self.assertEqual(reporte["lotes"][0]["cultivos"], "Trigo")

    def test_pestania_y_version_imprimible_respetan_la_unidad(self):
        self.client.force_login(self.editor)
        url = reverse("planificacion_reporte", args=[self.plan.pk])
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "Reporte económico")
        self.assertContains(respuesta, "Producción (t)")
        self.assertContains(respuesta, "4,00")  # rinde en t/ha

        self.editor.unidad_masa = "kg"
        self.editor.save(update_fields=["unidad_masa"])
        respuesta = self.client.get(url, {"imprimir": "1"})
        self.assertTemplateUsed(respuesta, "core/planificacion_reporte_imprimir.html")
        self.assertContains(respuesta, "Producción (kg)")
        self.assertContains(respuesta, "Rinde (kg/ha)")
        self.assertContains(respuesta, "window.print()")

    def test_reporte_de_otro_usuario_o_sin_resultado(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(reverse("planificacion_reporte", args=[self.plan.pk])).status_code, 404)
        self.client.force_login(self.editor)
        self.plan.estado = Planificacion.Estado.PENDIENTE
        self.plan.save(update_fields=["estado"])
        respuesta = self.client.get(reverse("planificacion_reporte", args=[self.plan.pk]))
        self.assertContains(respuesta, "disponible cuando la planificación termina")


class UnidadGlobalTest(ServiceTestCase):
    def test_conversiones(self):
        self.assertEqual(unidades.masa_a_vista(3.2, "kg"), 3200)
        self.assertEqual(unidades.masa_desde_vista(3200, "kg"), 3.2)
        self.assertEqual(unidades.por_masa_a_vista(250, "kg"), 0.25)
        self.assertEqual(unidades.costo_desde_vista("fsp", 0.25, "kg"), 250)
        self.assertEqual(unidades.costo_desde_vista("hc", 50, "kg"), 50)
        self.assertEqual(unidades.masa_a_vista(3.2, "t"), 3.2)

    def test_preferencia_se_guarda_por_usuario(self):
        self.client.force_login(self.editor)
        respuesta = self.client.post(reverse("preferencia_unidad"), {"unidad": "kg"})
        self.assertEqual(respuesta.status_code, 204)
        self.assertIn("unidad-cambiada", respuesta["HX-Trigger"])
        self.editor.refresh_from_db()
        self.assertEqual(self.editor.unidad_masa, "kg")
        self.assertEqual(self.client.post(reverse("preferencia_unidad"), {"unidad": "lb"}).status_code, 400)

    def test_precio_se_muestra_y_guarda_en_la_unidad_elegida(self):
        self.costo.valor = 250
        self.costo.configurado = True
        self.costo.save()
        self.editor.unidad_masa = "kg"
        self.editor.save(update_fields=["unidad_masa"])
        self.client.force_login(self.editor)
        url = reverse("costo_list")
        respuesta = self.client.get(url, {"tab": "detalle", "cultivo": self.cultivo.pk})
        self.assertContains(respuesta, 'value="0.25"')
        self.assertContains(respuesta, "USD/kg")

        self.client.post(f"{url}?tab=detalle&cultivo={self.cultivo.pk}", {
            f"costo_{self.costo.pk}": "0.3", f"original_costo_{self.costo.pk}": "0.25", "action": "save",
        })
        guardado = Costo.objects.filter(usuario=self.editor, cultivo=self.cultivo, tipo_costo=self.tipo).get()
        self.assertAlmostEqual(guardado.valor, 300)

    def test_parametros_de_planificacion_en_kg(self):
        self.costo.valor = 250
        self.costo.configurado = True
        self.costo.save()
        self.editor.unidad_masa = "kg"
        self.editor.save(update_fields=["unidad_masa"])
        self.client.force_login(self.editor)
        url = reverse("planificacion_parametros")
        respuesta = self.client.get(url, {"seccion": "precios"})
        self.assertContains(respuesta, 'value="0.25"')
        self.assertContains(respuesta, "USD/kg")
        self.client.post(f"{url}?seccion=precios", {
            f"valor_{self.costo.pk}": "0,2", f"original_{self.costo.pk}": "0.25",
        })
        self.costo.refresh_from_db()
        self.assertAlmostEqual(self.costo.valor, 200)


class ComparacionCompartidaTest(ServiceTestCase):
    def test_margenes_e_indiferencia_comparten_campanias_y_cultivos(self):
        self.client.force_login(self.editor)
        url = reverse("costo_list")
        self.client.get(url, {
            "tab": "margenes", "mb_campania": [str(self.campania.pk)], "mb_suelo": [str(self.suelo.pk)],
            "mb_cultivo": [str(self.cultivo.pk)], "mb_cultivo_mode": "selected",
        })
        respuesta = self.client.get(url, {"tab": "indiferencia"})
        self.assertEqual(respuesta.context["ri_selected_campanias"], [str(self.campania.pk)])
        self.assertEqual(respuesta.context["ri_selected_cultivos"], [str(self.cultivo.pk)])

        self.client.get(url, {"tab": "indiferencia", "ri_cultivo_mode": "all", "ri_campania": ["99"]})
        respuesta = self.client.get(url, {"tab": "margenes"})
        self.assertEqual(respuesta.context["mb_selected_campanias"], ["99"])
        self.assertEqual(respuesta.context["mb_cultivo_mode"], "all")
        self.assertEqual(respuesta.context["mb_selected_suelos"], [str(self.suelo.pk)])
