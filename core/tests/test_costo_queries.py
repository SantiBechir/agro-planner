from core.models import Campania, Costo, TipoCosto
from core.services.costos import consultar_costos
from core.services.costos import preparar_costos_cultivo
from django.urls import reverse
from .service_support import ServiceTestCase


class CostoQueryTest(ServiceTestCase):
    def test_crop_links_to_pending_rentals_and_saving_zero_reviews_only_that_row(self):
        for codigo in ("frc", "vr"):
            TipoCosto.objects.create(codigo=codigo, descripcion=codigo)
        for orden in (2, 3):
            Campania.objects.create(codigo=f"C{orden}", orden=orden)
        preparar_costos_cultivo(self.editor, self.cultivo)
        Costo.objects.filter(usuario=self.editor, lote=None).update(configurado=True)
        self.client.force_login(self.editor)
        url = reverse("costo_list") + f"?tab=detalle&cultivo={self.cultivo.pk}&pendientes=1"
        self.client.get(reverse("costo_list"), {"tab": "margenes"})
        tarjeta = self.client.get(reverse("cultivo_list"))
        self.assertContains(tarjeta, "6 costos de arrendamiento por lote pendientes")
        self.assertContains(tarjeta, url.replace("&", "&amp;"))
        detalle = self.client.get(url)
        self.assertContains(detalle, "Lote 1")
        self.assertEqual(detalle.context["arrendamiento_paginator"].count, 6)
        self.assertNotContains(detalle, "Precios y costos generales")
        renta, otra = detalle.context["costos_arrendamiento"][:2]
        resultado = self.client.post(url, {
            f"costo_{renta.pk}": "0", f"original_costo_{renta.pk}": "",
            f"costo_{otra.pk}": "", f"original_costo_{otra.pk}": "",
        })
        self.assertEqual(resultado.context["arrendamiento_paginator"].count, 5)
        self.assertNotContains(resultado, f'name="costo_{renta.pk}"')
        self.assertContains(resultado, f'name="costo_{otra.pk}"')

    def test_general_and_rental_pagination_are_independent(self):
        renta = TipoCosto.objects.create(codigo="frc", descripcion="Arrendamiento")
        for index in range(2, 10):
            campania = Campania.objects.create(codigo=f"C{index}", orden=index)
            Costo.objects.create(usuario=self.editor, cultivo=self.cultivo, campania=campania, tipo_costo=self.tipo, valor=index)
            Costo.objects.create(usuario=self.editor, cultivo=self.cultivo, campania=campania, tipo_costo=renta, lote=self.lote, valor=index)
        data = consultar_costos(self.editor, selected_page="2", selected_arrendamiento_page="1")
        self.assertEqual([c.valor for c in data["page_obj"]], [8, 9])
        self.assertEqual([c.valor for c in data["arrendamiento_page_obj"]], list(range(2, 9)))
        self.assertEqual(data["paginator"].count, 9)
        self.assertEqual(data["arrendamiento_paginator"].count, 8)
        filtered = consultar_costos(self.editor, selected_campania=str(self.campania.pk), selected_cultivo=str(self.cultivo.pk))
        self.assertEqual(list(filtered["page_obj"]), [self.costo])
        self.assertEqual(list(filtered["arrendamiento_page_obj"]), [])
