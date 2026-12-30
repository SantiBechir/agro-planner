from django.urls import reverse
from core.models import ConfiguracionCultivoUsuario, RendimientoCultivoSueloUsuario
from django.db import connection
from django.test import TestCase, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.contrib.auth import get_user_model
from core.views import cultivo_list, cultivo_create
from accounts.roles import EDITOR_ROLE, READER_ROLE, set_functional_role
from core.models import Cultivo, TipoSuelo, RendimientoCultivoSuelo, Lote, CompatibilidadCultivoSuelo, TipoCosto, Costo, Campania
from core.services.costos import COMPONENTES_SIEMBRA
from datetime import datetime, timedelta


User = get_user_model()


class CultivoListDirectTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="testuser@example.com",
            first_name="Test",
            last_name="User",
            password="password",
        )
        set_functional_role(self.user, READER_ROLE)
        self.factory = RequestFactory()

        # Create TipoSuelo
        self.suelo1 = TipoSuelo.objects.create(codigo="S1", nombre="Suelo 1")
        self.suelo2 = TipoSuelo.objects.create(codigo="S2", nombre="Suelo 2")

        # Create Cultivo
        self.cultivo = Cultivo.objects.create(
            codigo="SOJA_TEST",
            nombre="Soja Test",
            tipo=Cultivo.Tipo.PRINCIPAL,
            duracion_dias=120,
            siembra_inicio=10,
            siembra_fin=90,
            no_repetir_sin_intermedio=False
        )

        # Create Rendimientos
        RendimientoCultivoSuelo.objects.create(cultivo=self.cultivo, tipo_suelo=self.suelo1, valor=4.5)
        RendimientoCultivoSuelo.objects.create(cultivo=self.cultivo, tipo_suelo=self.suelo2, valor=3.2)

    def test_cultivo_list_direct_call(self):
        ConfiguracionCultivoUsuario.objects.create(usuario=self.user, cultivo=self.cultivo, habilitado_optimizacion=True)
        request = self.factory.get('/cultivos/')
        request.user = self.user

        response = cultivo_list(request)
        self.assertEqual(response.status_code, 200)

        # Verify rendered HTML content directly
        html = response.content.decode('utf-8')

        # Base year and base date calculation (sin año en tarjeta)
        base_year = datetime.now().year
        base_date = datetime(base_year, 6, 1)
        expected_inicio = (base_date + timedelta(days=9)).strftime("%d/%m")
        expected_fin = (base_date + timedelta(days=89)).strftime("%d/%m")

        self.assertIn("Suelo 1", html)
        self.assertTrue("4.5" in html or "4,5" in html, f"Expected 4.5 or 4,5 in html, got: {html}")
        self.assertIn("Suelo 2", html)
        self.assertNotIn("Suelo S1", html)
        self.assertIn("Período de siembra:", html)
        self.assertTrue("3.2" in html or "3,2" in html, f"Expected 3.2 or 3,2 in html, got: {html}")
        self.assertIn(f"{expected_inicio} al {expected_fin}", html)
        self.assertNotIn(f"/{base_year}", html)
        self.assertNotIn(f"ID: {self.cultivo.id}", html)
        self.assertIn("Habilitado", html)
        self.assertIn("De Renta", html)
        self.assertIn("Precargado", html)
        self.assertNotIn(">\n            Principal\n", html)

    def test_non_repeating_badge_uses_evitar_repetir_text(self):
        self.cultivo.no_repetir_sin_intermedio = True
        self.cultivo.save(update_fields=["no_repetir_sin_intermedio"])
        request = self.factory.get("/cultivos/")
        request.user = self.user
        html = cultivo_list(request).content.decode("utf-8")
        self.assertIn("Evitar repetir 2 años consecutivos", html)
        self.assertNotIn("No repetir 2 años consecutivos", html)

    def test_cultivo_list_requires_authentication(self):
        response = self.client.get("/cultivos/")

        self.assertRedirects(response, "/login/?next=/cultivos/")

    def test_cultivo_list_shows_disabled_optimization_status(self):
        self.cultivo.habilitado_optimizacion = False
        self.cultivo.save(update_fields=["habilitado_optimizacion"])

        request = self.factory.get('/cultivos/')
        request.user = self.user
        response = cultivo_list(request)

        html = response.content.decode('utf-8')
        self.assertIn("No habilitado", html)

    def test_economic_status_uses_pending_cost_count(self):
        tipo = TipoCosto.objects.create(codigo="sc", descripcion="Costo")
        Costo.objects.create(usuario=self.user,
            cultivo=self.cultivo,
            tipo_costo=tipo,
            valor=0,
            configurado=False,
        )

        request = self.factory.get('/cultivos/')
        request.user = self.user
        response = cultivo_list(request)

        html = response.content.decode('utf-8')
        self.assertIn("1 valor económico pendiente", html)
        self.assertNotIn("Pendiente de configuración económica", html)

    def test_barbecho_is_not_listed(self):
        Cultivo.objects.create(
            codigo="BARBECHO",
            nombre="Barbecho",
            tipo=Cultivo.Tipo.OTRO,
            duracion_dias=30,
            siembra_inicio=1,
            siembra_fin=30,
            habilitado_optimizacion=False,
        )

        request = self.factory.get('/cultivos/')
        request.user = self.user
        response = cultivo_list(request)

        html = response.content.decode('utf-8')
        self.assertNotIn(">\n            BARBECHO\n", html)

    def test_cultivo_list_query_count_is_bounded_regardless_of_crop_count(self):
        suelo3 = TipoSuelo.objects.create(codigo="S3", nombre="Suelo 3")
        RendimientoCultivoSuelo.objects.create(cultivo=self.cultivo, tipo_suelo=suelo3, valor=2.1)
        campania = Campania.objects.create(codigo="C1", orden=1)
        tipo_fsp = TipoCosto.objects.create(codigo="fsp", descripcion="Precio")
        tipo_frc = TipoCosto.objects.create(codigo="frc", descripcion="Arrendamiento")
        lote = Lote.objects.create(
            usuario=self.user,
            codigo="L1",
            nombre="Lote 1",
            superficie_ha=100,
            max_cultivos_principales=2,
            max_cultivos_secundarios=1,
            tipo_suelo=self.suelo1,
        )
        for index in range(8):
            cultivo = Cultivo.objects.create(
                codigo=f"CROP_{index}",
                nombre=f"Cultivo {index}",
                tipo=Cultivo.Tipo.PRINCIPAL,
                duracion_dias=120,
                siembra_inicio=10,
                siembra_fin=90,
            )
            for suelo_idx, suelo in enumerate((self.suelo1, self.suelo2, suelo3), start=1):
                RendimientoCultivoSuelo.objects.create(
                    cultivo=cultivo, tipo_suelo=suelo, valor=float(suelo_idx)
                )
            Costo.objects.create(
                es_referencia=True,
                cultivo=cultivo,
                tipo_costo=tipo_fsp,
                campania=campania,
                valor=300.0,
            )
            Costo.objects.create(
                usuario=self.user,
                cultivo=cultivo,
                tipo_costo=tipo_frc,
                campania=campania,
                lote=lote,
                valor=0.0,
                configurado=False,
            )

        for role in (EDITOR_ROLE, READER_ROLE):
            set_functional_role(self.user, role)
            request = self.factory.get("/cultivos/")
            request.user = self.user
            with CaptureQueriesContext(connection) as ctx:
                response = cultivo_list(request)
            self.assertEqual(response.status_code, 200)
            self.assertLessEqual(
                len(ctx),
                6,
                f"Expected <= 6 queries for role {role}, got {len(ctx)}",
            )
            html = response.content.decode("utf-8")
            self.assertIn("1 costo de arrendamiento por lote pendiente", html)
            self.assertIn("Suelo 3", html)


class CultivoCreateDirectTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="testuser@example.com",
            first_name="Test",
            last_name="User",
            password="password",
        )
        set_functional_role(self.user, EDITOR_ROLE)
        self.factory = RequestFactory()
        self.suelo1 = TipoSuelo.objects.create(codigo="S1", nombre="Suelo 1")
        self.campania1 = Campania.objects.create(codigo="C1", orden=1)
        self.campania2 = Campania.objects.create(codigo="C2", orden=2)
        Lote.objects.create(usuario=self.user,
            codigo="L1",
            nombre="Lote 1",
            superficie_ha=100,
            max_cultivos_principales=2,
            max_cultivos_secundarios=1,
            tipo_suelo=self.suelo1,
        )
        Lote.objects.create(usuario=self.user,
            codigo="L2",
            nombre="Lote 2",
            superficie_ha=80,
            max_cultivos_principales=2,
            max_cultivos_secundarios=1,
            tipo_suelo=self.suelo1,
        )
        for codigo in (
            "fsp", *COMPONENTES_SIEMBRA, "hc", "frc", "vr", "tf",
            "scp", "cp", "st", "cst", "clt",
        ):
            TipoCosto.objects.create(codigo=codigo, descripcion=codigo)

    def test_cultivo_create_and_list(self):
        base_year = datetime.now().year
        data = {
            "nombre": "Girasol Hibrido",
            "tipo": "principal",
            "duracion_dias": "110",
            "siembra_inicio_fecha": f"{base_year}-06-15",
            "siembra_fin_fecha": f"{base_year}-08-24",
            "no_repetir_sin_intermedio": "on",
            f"rendimiento_{self.suelo1.id}": "3.8"
        }
        request = self.factory.post('/cultivos/crear/', data)
        request.user = self.user

        # Mock messages framework
        from django.contrib.messages.storage.base import BaseStorage
        class DummyStorage(BaseStorage):
            def _get(self):
                return [], True
            def _store(self, messages, response, *args, **kwargs):
                return []
        setattr(request, '_messages', DummyStorage(request))

        response = cultivo_create(request)
        self.assertEqual(response.status_code, 200)

        # Verify DB entries
        cultivo_obj = Cultivo.objects.get(codigo="GIRASOL HIBRIDO")
        self.assertEqual(cultivo_obj.nombre, "Girasol Hibrido")
        self.assertEqual(cultivo_obj.creado_por, self.user)
        self.assertEqual(cultivo_obj.tipo, Cultivo.Tipo.PRINCIPAL)
        self.assertEqual(cultivo_obj.duracion_dias, 110)
        self.assertEqual(cultivo_obj.siembra_inicio, 15)
        self.assertEqual(cultivo_obj.siembra_fin, 85)
        self.assertTrue(cultivo_obj.no_repetir_sin_intermedio)
        self.assertFalse(cultivo_obj.habilitado_optimizacion)

        # Verify yields and compatibilities
        rend = RendimientoCultivoSuelo.objects.get(cultivo=cultivo_obj, tipo_suelo=self.suelo1)
        self.assertEqual(rend.valor, 3.8)
        compat = CompatibilidadCultivoSuelo.objects.get(cultivo=cultivo_obj, tipo_suelo=self.suelo1)
        self.assertTrue(compat.compatible)

        costos = Costo.objects.filter(cultivo=cultivo_obj)
        self.assertEqual(costos.count(), 31)
        self.assertFalse(costos.filter(configurado=True).exists())
        self.assertEqual(
            costos.filter(tipo_costo__codigo="fsp", campania__isnull=False).count(),
            2,
        )
        self.assertEqual(
            costos.filter(
                tipo_costo__codigo="frc",
                campania__isnull=False,
                lote__isnull=False,
            ).count(),
            4,
        )

        # Verify rendered HTML
        html = response.content.decode('utf-8')
        self.assertIn("GIRASOL", html)
        self.assertTrue("3.8" in html or "3,8" in html)
        self.assertIn("Evitar repetir 2 años consecutivos", html)
        self.assertIn("data-draggable-modal", html)

    def test_cultivo_create_with_day_and_month_without_year(self):
        from django.contrib.messages.storage.base import BaseStorage

        class DummyStorage(BaseStorage):
            def _get(self):
                return [], True
            def _store(self, messages, response, *args, **kwargs):
                return []

        # Ventana que cruza fin de año calendario: 15/11 al 10/01
        data = {
            "nombre": "Soja Tardia",
            "tipo": "secundario",
            "duracion_dias": "120",
            "siembra_inicio_dia": "15",
            "siembra_inicio_mes": "11",
            "siembra_fin_dia": "10",
            "siembra_fin_mes": "1",
            f"rendimiento_{self.suelo1.id}": "2.9",
        }
        request = self.factory.post("/cultivos/crear/", data)
        request.user = self.user
        setattr(request, "_messages", DummyStorage(request))
        response = cultivo_create(request)
        self.assertEqual(response.status_code, 200)

        cultivo = Cultivo.objects.get(codigo="SOJA TARDIA")
        base_year = datetime.now().year
        base_date = datetime(base_year, 6, 1)
        self.assertEqual(cultivo.siembra_inicio, (datetime(base_year, 11, 15) - base_date).days + 1)
        self.assertEqual(cultivo.siembra_fin, (datetime(base_year + 1, 1, 10) - base_date).days + 1)
        html = response.content.decode("utf-8")
        self.assertIn("15/11 al 10/01", html)

        # Fecha inválida (30 de febrero) debe rechazarse sin crear cultivo
        invalido = {**data, "nombre": "Invalido", "siembra_fin_dia": "30", "siembra_fin_mes": "2"}
        request_bad = self.factory.post("/cultivos/crear/", invalido)
        request_bad.user = self.user
        setattr(request_bad, "_messages", DummyStorage(request_bad))
        cultivo_create(request_bad)
        self.assertFalse(Cultivo.objects.filter(codigo="INVALIDO").exists())

    def test_origin_badges_and_edit_own_crop_keeps_codigo_immutable(self):
        self.client.force_login(self.user)
        precargado = Cultivo.objects.create(
            codigo="TRIGO_BASE",
            nombre="Trigo Base",
            tipo=Cultivo.Tipo.PRINCIPAL,
            duracion_dias=120,
            siembra_inicio=10,
            siembra_fin=70,
        )
        otro_editor = User.objects.create_user(
            email="otro_editor@example.com", first_name="Otro", last_name="Editor", password="password"
        )
        set_functional_role(otro_editor, EDITOR_ROLE)
        ajeno = Cultivo.objects.create(
            codigo="POROTO_AJENO",
            nombre="Poroto Ajeno",
            creado_por=otro_editor,
            tipo=Cultivo.Tipo.PRINCIPAL,
            duracion_dias=110,
            siembra_inicio=100,
            siembra_fin=160,
        )
        self.client.post(reverse("cultivo_create"), {
            "nombre": "Frijol Blanco",
            "tipo": "principal",
            "duracion_dias": "100",
            "siembra_inicio_dia": "16",
            "siembra_inicio_mes": "6",
            "siembra_fin_dia": "16",
            "siembra_fin_mes": "9",
            f"rendimiento_{self.suelo1.id}": "2.0",
        })
        propio = Cultivo.objects.get(codigo="FRIJOL BLANCO")
        RendimientoCultivoSueloUsuario.objects.create(
            usuario=self.user, cultivo=propio, tipo_suelo=self.suelo1, valor=2.1
        )

        # Badges de origen y botón Editar solo en el cultivo propio
        html = self.client.get(reverse("cultivo_list")).content.decode("utf-8")
        self.assertIn("Precargado", html)
        self.assertIn("Propio", html)
        self.assertIn("De usuario", html)
        self.assertIn(f'aria-label="Editar cultivo {propio.nombre}"', html)
        self.assertNotIn(f'aria-label="Editar cultivo {precargado.nombre}"', html)
        self.assertNotIn(f'aria-label="Editar cultivo {ajeno.nombre}"', html)

        # Editar cultivo propio (en toneladas)
        edit_url = reverse("cultivo_update", args=[propio.pk])
        response = self.client.post(edit_url, {
            "nombre": "Poroto Blanco",
            "tipo": "secundario",
            "duracion_dias": "115",
            "siembra_inicio_dia": "1",
            "siembra_inicio_mes": "7",
            "siembra_fin_dia": "31",
            "siembra_fin_mes": "8",
            "no_repetir_sin_intermedio": "on",
            f"rendimiento_{self.suelo1.id}": "2,75",
        })
        self.assertEqual(response.status_code, 200)
        propio.refresh_from_db()
        # Código inmutable para no romper snapshots históricos
        self.assertEqual(propio.codigo, "FRIJOL BLANCO")
        self.assertEqual(propio.nombre, "Poroto Blanco")
        self.assertEqual(propio.tipo, Cultivo.Tipo.SECUNDARIO)
        self.assertEqual(propio.duracion_dias, 115)
        self.assertTrue(propio.no_repetir_sin_intermedio)
        self.assertAlmostEqual(
            RendimientoCultivoSuelo.objects.get(cultivo=propio, tipo_suelo=self.suelo1).valor,
            2.75,
        )
        self.assertAlmostEqual(
            RendimientoCultivoSueloUsuario.objects.get(
                usuario=self.user, cultivo=propio, tipo_suelo=self.suelo1
            ).valor,
            2.75,
        )
        self.assertContains(response, "POROTO BLANCO")

        # Nombre duplicado reabre modal de edición sin alterar el cultivo
        dup_resp = self.client.post(edit_url, {
            "nombre": "Trigo Base",
            "tipo": "principal",
            "duracion_dias": "115",
            "siembra_inicio_dia": "1",
            "siembra_inicio_mes": "7",
            "siembra_fin_dia": "31",
            "siembra_fin_mes": "8",
            f"rendimiento_{self.suelo1.id}": "2.75",
        })
        self.assertEqual(dup_resp.status_code, 200)
        self.assertContains(dup_resp, "Ya existe un cultivo con el nombre")
        propio.refresh_from_db()
        self.assertEqual(propio.nombre, "Poroto Blanco")

        # No puede editar cultivo precargado ni ajeno (403)
        self.assertEqual(
            self.client.post(reverse("cultivo_update", args=[precargado.pk]), {
                "nombre": "Hack", "tipo": "principal", "duracion_dias": "90",
                "siembra_inicio_dia": "1", "siembra_inicio_mes": "6",
                "siembra_fin_dia": "1", "siembra_fin_mes": "7",
                f"rendimiento_{self.suelo1.id}": "1",
            }).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse("cultivo_update", args=[ajeno.pk]), {
                "nombre": "Hack", "tipo": "principal", "duracion_dias": "90",
                "siembra_inicio_dia": "1", "siembra_inicio_mes": "6",
                "siembra_fin_dia": "1", "siembra_fin_mes": "7",
                f"rendimiento_{self.suelo1.id}": "1",
            }).status_code,
            403,
        )
