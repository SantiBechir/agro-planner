from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse

from core.models import AsignacionLoteSlot, Cultivo, Lote, Planificacion, SlotSiembra
from .service_support import ServiceTestCase


class AdminDeleteTest(ServiceTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = get_user_model().objects.create_superuser(
            email="admin-delete@example.com", password="password",
            first_name="Admin", last_name="Test",
        )
        cls.editor.is_staff = True
        cls.editor.save(update_fields=["is_staff"])
        cls.editor.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="core", codename__in=("delete_lote", "delete_cultivo", "change_cultivo")
        ))

    def setUp(self):
        self.custom = Cultivo.objects.create(
            codigo="CUSTOM", nombre="Personalizado", creado_por=self.editor,
            duracion_dias=100, siembra_inicio=1, siembra_fin=60,
        )
        self.client.force_login(self.admin)

    def delete_url(self, obj):
        return reverse(f"admin:core_{obj._meta.model_name}_delete", args=[obj.pk])

    def test_superuser_can_delete_user_crop_and_lot(self):
        for obj in (self.custom, self.lote):
            with self.subTest(model=obj._meta.model_name):
                self.assertEqual(self.client.get(self.delete_url(obj)).status_code, 200)
                self.assertEqual(self.client.post(self.delete_url(obj), {"post": "yes"}).status_code, 302)
                self.assertFalse(type(obj).objects.filter(pk=obj.pk).exists())

    def test_seeded_crop_is_blocked_even_by_direct_post(self):
        response = self.client.post(self.delete_url(self.cultivo), {"post": "yes"})
        self.assertContains(response, "no tiene creador registrado ni origen de usuario verificado")
        self.assertTrue(Cultivo.objects.filter(pk=self.cultivo.pk).exists())

    def test_superuser_can_verify_and_delete_crop_without_creator(self):
        change_url = reverse("admin:core_cultivo_change", args=[self.cultivo.pk])
        response = self.client.post(change_url, {
            "codigo": self.cultivo.codigo, "nombre": self.cultivo.nombre,
            "tipo": self.cultivo.tipo, "duracion_dias": self.cultivo.duracion_dias,
            "siembra_inicio": self.cultivo.siembra_inicio, "siembra_fin": self.cultivo.siembra_fin,
            "origen_usuario_verificado": "on", "_save": "Guardar",
        })
        self.assertEqual(response.status_code, 302)
        self.cultivo.refresh_from_db()
        self.assertTrue(self.cultivo.origen_usuario_verificado)
        self.assertIsNone(self.cultivo.creado_por_id)
        response = self.client.post(self.delete_url(self.cultivo), {"post": "yes"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Cultivo.objects.filter(pk=self.cultivo.pk).exists())

    def test_verified_crop_still_protected_when_in_plan(self):
        self.cultivo.origen_usuario_verificado = True
        self.cultivo.save(update_fields=["origen_usuario_verificado"])
        Planificacion.objects.create(nombre="Guardada", usuario=self.editor,
                                     escenario={"cultivos": [self.cultivo.pk]})
        response = self.client.post(self.delete_url(self.cultivo), {"post": "yes"})
        self.assertContains(response, "está incluido en una planificación guardada")
        self.assertTrue(Cultivo.objects.filter(pk=self.cultivo.pk).exists())

    def test_staff_cannot_verify_crop_origin(self):
        self.client.force_login(self.editor)
        response = self.client.post(reverse("admin:core_cultivo_change", args=[self.cultivo.pk]), {
            "codigo": self.cultivo.codigo, "nombre": self.cultivo.nombre,
            "tipo": self.cultivo.tipo, "duracion_dias": self.cultivo.duracion_dias,
            "siembra_inicio": self.cultivo.siembra_inicio, "siembra_fin": self.cultivo.siembra_fin,
            "origen_usuario_verificado": "on", "_save": "Guardar",
        })
        self.assertEqual(response.status_code, 403)
        self.cultivo.refresh_from_db()
        self.assertFalse(self.cultivo.origen_usuario_verificado)

    def test_saved_scenario_and_snapshot_block_unassigned_items(self):
        Planificacion.objects.create(
            nombre="Guardada", usuario=self.editor, estado=Planificacion.Estado.COMPLETADO,
            escenario={"cultivos": [self.custom.pk]},
            datos_entrada={"etiquetas": {"lotes": [{"id": self.lote.pk}]}},
        )
        for obj in (self.custom, self.lote):
            with self.subTest(model=obj._meta.model_name):
                response = self.client.post(self.delete_url(obj), {"post": "yes"})
                self.assertContains(response, "está incluido en una planificación guardada")
                self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists())

    def test_assignment_blocks_deletion(self):
        plan = Planificacion.objects.create(nombre="Anterior", usuario=self.editor)
        slot = SlotSiembra.objects.create(codigo="T1", orden=1, campania=self.campania)
        AsignacionLoteSlot.objects.create(planificacion=plan, lote=self.lote, cultivo=self.custom, slot=slot)
        for obj in (self.custom, self.lote):
            self.assertContains(self.client.post(self.delete_url(obj), {"post": "yes"}),
                                "está incluido en una planificación guardada")
            self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists())

    def test_pending_snapshot_blocks_unassigned_crop_and_lot(self):
        Planificacion.objects.create(
            nombre="Pendiente", usuario=self.editor,
            datos_entrada={"etiquetas": {
                "cultivos": [{"id": self.custom.pk}], "lotes": [{"id": self.lote.pk}],
            }},
        )
        for obj in (self.custom, self.lote):
            self.assertContains(self.client.post(self.delete_url(obj), {"post": "yes"}),
                                "está incluido en una planificación guardada")
            self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists())

    def test_bulk_delete_blocks_entire_selection_when_one_crop_is_protected(self):
        url = reverse("admin:core_cultivo_changelist")
        data = {"action": "delete_selected", "_selected_action": [self.custom.pk, self.cultivo.pk], "post": "yes"}
        response = self.client.post(url, data)
        self.assertContains(response, "no tiene creador registrado ni origen de usuario verificado")
        self.assertTrue(Cultivo.objects.filter(pk=self.custom.pk).exists())
        self.assertTrue(Cultivo.objects.filter(pk=self.cultivo.pk).exists())

    def test_bulk_delete_blocks_lots_in_saved_plans(self):
        other = Lote.objects.create(
            usuario=self.editor, codigo="J2", nombre="Lote 2", superficie_ha=10,
            tipo_suelo=self.suelo, max_cultivos_principales=10, max_cultivos_secundarios=10,
        )
        Planificacion.objects.create(nombre="Guardada", usuario=self.editor,
                                     escenario={"lotes": [self.lote.pk]})
        response = self.client.post(reverse("admin:core_lote_changelist"), {
            "action": "delete_selected", "_selected_action": [self.lote.pk, other.pk], "post": "yes",
        })
        self.assertContains(response, "está incluido en una planificación guardada")
        self.assertEqual(Lote.objects.filter(pk__in=[self.lote.pk, other.pk]).count(), 2)

    def test_bulk_delete_allows_unprotected_crops(self):
        response = self.client.post(reverse("admin:core_cultivo_changelist"), {
            "action": "delete_selected", "_selected_action": [self.custom.pk], "post": "yes",
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Cultivo.objects.filter(pk=self.custom.pk).exists())

    def test_staff_with_delete_permission_cannot_delete_or_use_bulk_action(self):
        self.client.force_login(self.editor)
        for obj in (self.custom, self.lote):
            with self.subTest(model=obj._meta.model_name):
                self.assertEqual(self.client.post(self.delete_url(obj), {"post": "yes"}).status_code, 403)
                url = reverse(f"admin:core_{obj._meta.model_name}_changelist")
                self.client.post(url, {"action": "delete_selected", "_selected_action": [obj.pk], "post": "yes"})
                self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists())
