from unittest.mock import patch

from django.urls import reverse

from core.models import Ambiente, Campania, ConfiguracionCultivoUsuario, Costo, Lote, TipoCosto
from core.services import lotes
from core.services.arrendamientos import completar_arrendamientos
from .service_support import ServiceTestCase


class LoteServiceTest(ServiceTestCase):
    def test_unconfigured_crop_inherits_price_and_shows_rentals_on_first_visit(self):
        ConfiguracionCultivoUsuario.objects.filter(usuario=self.editor).delete()
        self.costo.delete()
        Costo.objects.create(es_referencia=True, cultivo=self.cultivo, tipo_costo=self.tipo,
                             campania=self.campania, valor=250)
        for codigo in ("frc", "vr"):
            TipoCosto.objects.create(codigo=codigo)
        for orden in (2, 3):
            Campania.objects.create(codigo=f"C{orden}", orden=orden)
        nuevo = lotes.crear_lote(self.editor, nombre="Nuevo", ambientes=[(self.suelo.pk, "M", 10)])
        pendientes = Costo.objects.filter(usuario=self.editor, lote=nuevo, cultivo=self.cultivo, configurado=False)
        self.assertEqual(pendientes.count(), 6)
        self.client.force_login(self.editor)
        tarjeta = self.client.get(reverse("cultivo_list"))
        self.assertContains(tarjeta, "6 costos de arrendamiento por lote pendientes")
        self.assertNotContains(tarjeta, "Listo para habilitar")
        self.assertFalse(ConfiguracionCultivoUsuario.objects.filter(usuario=self.editor).exists())

        # La reparación completa también el lote anterior y conserva los valores revisados.
        revisado = pendientes.first()
        revisado.valor, revisado.configurado = 0, True
        revisado.save()
        for _ in range(2):
            completar_arrendamientos(Lote.objects.all())
        self.assertEqual(pendientes.count(), 5)
        self.assertEqual(Costo.objects.filter(lote=self.lote, configurado=False).count(), 6)
        self.assertFalse(Costo.objects.filter(usuario=self.reader).exists())
        revisado.refresh_from_db()
        self.assertTrue(revisado.configurado)
        self.assertEqual(revisado.valor, 0)

    def test_reference_rentals_populate_new_lots_and_upgrade_only_unreviewed_rows(self):
        ConfiguracionCultivoUsuario.objects.filter(usuario=self.editor).delete()
        self.costo.delete()
        Costo.objects.create(es_referencia=True, cultivo=self.cultivo, tipo_costo=self.tipo,
                             campania=self.campania, valor=250)
        frc = TipoCosto.objects.create(codigo="frc")
        vr = TipoCosto.objects.create(codigo="vr")
        Costo.objects.create(es_referencia=True, cultivo=self.cultivo, tipo_costo=frc,
                             campania=self.campania, valor=232)
        Costo.objects.create(es_referencia=True, cultivo=self.cultivo, tipo_costo=vr,
                             campania=self.campania, valor=0.0)
        revisado = Costo.objects.create(
            usuario=self.editor, lote=self.lote, cultivo=self.cultivo,
            tipo_costo=frc, campania=self.campania, valor=0, configurado=True,
        )
        pendiente = Costo.objects.create(
            usuario=self.editor, lote=self.lote, cultivo=self.cultivo,
            tipo_costo=vr, campania=self.campania, valor=0, configurado=False,
        )
        nuevo = lotes.crear_lote(self.editor, nombre="Con Excel", ambientes=[(self.suelo.pk, "M", 10)])
        self.assertFalse(Costo.objects.filter(usuario=self.editor, lote=nuevo, configurado=False).exists())
        self.assertEqual(Costo.objects.get(usuario=self.editor, lote=nuevo, tipo_costo=frc).valor, 232)
        self.assertEqual(Costo.objects.get(usuario=self.editor, lote=nuevo, tipo_costo=vr).valor, 0.0)

        completar_arrendamientos(Lote.objects.filter(pk=self.lote.pk))
        revisado.refresh_from_db()
        pendiente.refresh_from_db()
        self.assertEqual(revisado.valor, 0)
        self.assertTrue(revisado.configurado)
        self.assertTrue(pendiente.configurado)

        self.client.force_login(self.editor)
        tarjeta = self.client.get(reverse("cultivo_list"))
        self.assertContains(tarjeta, "Habilitado")
        self.assertNotContains(tarjeta, "pendiente")

    def test_create_rolls_back_lote_when_ambiente_persistence_fails(self):
        with patch("core.services.lotes.Ambiente.objects.bulk_create", side_effect=RuntimeError("fallo")):
            with self.assertRaises(RuntimeError):
                lotes.crear_lote(self.editor, nombre="Nuevo", ambientes=[(self.suelo.pk, "A", 20)])
        self.assertEqual(Lote.objects.count(), 1)
        self.assertEqual(Ambiente.objects.count(), 1)

    def test_update_restores_lote_and_original_ambientes_on_failure(self):
        before = list(Ambiente.objects.values())
        with patch("core.services.lotes.Ambiente.objects.bulk_create", side_effect=RuntimeError("fallo")):
            with self.assertRaises(RuntimeError):
                lotes.actualizar_lote(
                    self.editor, self.lote.pk, nombre="Modificado",
                    ambientes=[(self.suelo.pk, "A", 20)],
                )
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.nombre, "Lote 1")
        self.assertEqual(self.lote.superficie_ha, 10)
        self.assertTrue(self.lote.habilitado)
        self.assertEqual(list(Ambiente.objects.values()), before)
