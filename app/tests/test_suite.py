from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agents.analyzer import analyze_lead, extract_city_from_address, extract_clean_company_name
from agents.message_generator import generate_trigger_message
from agents.scorer import score_lead
from automation.pipeline import (
    AutomationEngine,
    is_opt_out_message,
    is_within_business_hours,
)
from database.supabase import LeadRepository
from ingestion import ingest_excel, lead_processor
from utils.detector import classify_website
from utils.phone import format_phone_display, is_mobile_phone, normalize_phone


class TestUtilsAndAgents(unittest.TestCase):
    def test_phone_normalization_and_display(self):
        self.assertEqual(normalize_phone("(11) 99999-1234"), "5511999991234")
        self.assertEqual(normalize_phone("+55 11 3331-4815"), "551133314815")
        self.assertEqual(normalize_phone("011 99999-8888 / 11 2222-3333"), "5511999998888")
        self.assertIsNone(normalize_phone("### in progress ###"))
        self.assertIsNone(normalize_phone("123"))
        self.assertTrue(is_mobile_phone("5511999991234"))
        self.assertFalse(is_mobile_phone("551133314815"))
        self.assertEqual(format_phone_display("5511999991234"), "(11) 99999-1234")

    def test_website_classification(self):
        self.assertEqual(classify_website(None), (False, "no_site"))
        self.assertEqual(classify_website("https://instagram.com/clinica"), (False, "social_only"))
        self.assertEqual(classify_website("https://Taplink.cc/meucontato"), (False, "aggregator_only"))
        self.assertEqual(classify_website("https://linktr.ee/escritorio"), (False, "aggregator_only"))
        self.assertEqual(classify_website("https://meuconsultorio.wixsite.com/home"), (False, "amateur_builder"))
        self.assertEqual(classify_website("https://escritoriosilva.com.br"), (True, "has_real_site"))

    def test_analyzer_and_scorer(self):
        self.assertEqual(
            extract_clean_company_name("Advogado Trabalhista | Ricardo Cernew em São Bernardo do Campo - SP"),
            "Ricardo Cernew",
        )
        self.assertEqual(
            extract_clean_company_name("Souza Santos Advocacia. Advogado em São Bernardo"),
            "Souza Santos Advocacia",
        )
        self.assertEqual(
            extract_city_from_address("Rua Jurubatuba, 1350, São Bernardo do Campo, São Paulo, 09725-220"),
            "São Bernardo do Campo",
        )

        lead = {
            "company_name": "Clínica Vida | Estética em Santo André",
            "phone": "5511988887777",
            "website": "https://instagram.com/clinicavida",
            "category": "Clínica de Estética",
            "address": "Av. Portugal, 100, Santo André, São Paulo, 09040-000",
            "rating": 4.8,
        }
        analysis = analyze_lead(lead)
        self.assertEqual(analysis["clean_name"], "Clínica Vida")
        self.assertEqual(analysis["clean_city"], "Santo André")
        self.assertEqual(analysis["site_diagnosis"], "social_only")

        scored = score_lead(lead, min_score=60)
        self.assertTrue(scored["is_relevant"])
        self.assertGreaterEqual(scored["score"], 85)

    def test_trigger_message_generation(self):
        lead = {
            "company_name": "Dra. Ana Estética",
            "phone": "5511988887777",
            "website": None,
            "category": "Clínica de Estética",
            "address": "Rua A, 10, São Bernardo do Campo, SP",
        }
        msg = generate_trigger_message(lead, use_ai=False)
        self.assertIn("Dra. Ana Estética", msg)
        self.assertIn("São Bernardo do Campo", msg)
        self.assertIn("sem um site oficial", msg)

        custom = generate_trigger_message(
            lead,
            custom_template="Oi {nome}, vi vocês em {cidade} ({categoria})!",
            use_ai=False,
        )
        self.assertEqual(custom, "Oi Dra. Ana Estética, vi vocês em São Bernardo do Campo (Clínica de Estética)!")


class TestRepositoryAndAutomation(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test_agente.db"
        self.repo = LeadRepository(db_path=self.db_path)
        # Prevent Supabase network calls during unit tests
        self.repo._pg_available = False
        self.repo._pg_last_check = 9999999999.0

    def tearDown(self):
        self._tmp.cleanup()

    def test_repository_crud_dedup_and_variants(self):
        with patch.object(lead_processor, "db", self.repo):
            r1 = lead_processor.process_and_save_lead(
                {
                    "Name": "Barbearia Prime",
                    "Phone": "(11) 97777-6666",
                    "Category": "Barbearia",
                    "Address": "Rua 1, 10, São Paulo, SP",
                    "Website": "",
                },
                source="test",
            )
            self.assertTrue(r1["inserted"])
            self.assertTrue(r1["relevant"])

            # Duplicate phone should be ignored
            r2 = lead_processor.process_and_save_lead(
                {
                    "Name": "Barbearia Prime Copy",
                    "Phone": "5511977776666",
                    "Category": "Barbearia",
                },
                source="test",
            )
            self.assertFalse(r2["inserted"])

            # Duplicate without phone should also be deduplicated by name+address
            n1 = lead_processor.process_and_save_lead(
                {"Name": "Sem Telefone Ltda", "Address": "Rua X, 1"},
                source="test",
            )
            n2 = lead_processor.process_and_save_lead(
                {"Name": "Sem Telefone Ltda", "Address": "Rua X, 1"},
                source="test",
            )
            self.assertTrue(n1["inserted"])
            self.assertFalse(n2["inserted"])

        # BR 9th digit variant lookup (12 digits matches 13 digits stored)
        found = self.repo.find_lead_by_phone_variants("551177776666")
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], r1["lead_id"])

        # CSV export
        csv_text = self.repo.export_leads_csv(bucket="relevant")
        self.assertIn("Barbearia Prime", csv_text)
        self.assertIn("5511977776666", csv_text)

        # Delete lead
        self.assertTrue(self.repo.delete_lead(n1["lead_id"]))
        self.assertIsNone(self.repo.get_lead_by_id(n1["lead_id"]))

    def test_manual_requeue_promotes_to_relevant_queue(self):
        with patch.object(lead_processor, "db", self.repo):
            r = lead_processor.process_and_save_lead(
                {
                    "Name": "Empresa Com Site",
                    "Phone": "(11) 91234-5678",
                    "Website": "https://empresacomsite.com.br",
                    "Category": "Advocacia",
                },
                source="test",
            )
        lead = self.repo.get_lead_by_id(r["lead_id"])
        self.assertFalse(lead["is_relevant"])
        self.assertEqual(lead["message_status"], "skipped")

        # User manually queues the lead from dashboard
        self.repo.update_lead_message(lead["id"], "Olá personalizado!", message_status="queued")
        updated = self.repo.get_lead_by_id(lead["id"])
        self.assertTrue(updated["is_relevant"])
        self.assertEqual(updated["message_status"], "queued")
        queue = self.repo.list_leads(bucket="will_receive")
        self.assertEqual(len(queue), 1)

    def test_csv_ingestion_pipeline(self):
        csv_file = Path(self._tmp.name) / "leads_sample.csv"
        csv_file.write_text(
            "Name,Phone,Website,Category,Address\n"
            "Studio Bella,(11) 98888-1111,,Clínica de Estética,\"Rua B, 50, Santo André, SP\"\n"
            "Escritório Forte,(11) 98888-2222,https://forte.com.br,Advocacia,\"Rua C, 99, São Paulo, SP\"\n",
            encoding="utf-8",
        )
        with patch.object(ingest_excel, "db", self.repo), patch.object(lead_processor, "db", self.repo):
            res = ingest_excel.ingest_excel_file(csv_file, force=False)
            self.assertEqual(res["total"], 2)
            self.assertEqual(res["inserted"], 2)
            self.assertEqual(res["relevant"], 1)

            # Second pass without force skips already processed file
            res2 = ingest_excel.ingest_excel_file(csv_file, force=False)
            self.assertTrue(res2["skipped_file"])

    def test_business_hours_and_opt_out_detection(self):
        cfg = {"business_hours_enabled": True, "work_start_hour": 8, "work_end_hour": 20, "work_weekdays_only": True}
        # Wednesday 14:00 -> allowed
        ok, reason = is_within_business_hours(cfg, now_dt=datetime(2026, 11, 25, 14, 0))
        self.assertTrue(ok)
        self.assertIsNone(reason)
        # Wednesday 22:00 -> blocked
        ok, reason = is_within_business_hours(cfg, now_dt=datetime(2026, 11, 25, 22, 0))
        self.assertFalse(ok)
        self.assertIn("horário comercial", reason)
        # Sunday 14:00 -> blocked when weekdays_only=True
        ok, reason = is_within_business_hours(cfg, now_dt=datetime(2026, 11, 29, 14, 0))
        self.assertFalse(ok)

        self.assertTrue(is_opt_out_message("Por favor, NÃO TENHO INTERESSE"))
        self.assertTrue(is_opt_out_message("pare de mandar mensagem"))
        self.assertFalse(is_opt_out_message("Olá! Pode me mandar a prévia sim!"))

    def test_autopilot_dispatch_cycle_and_incoming_reply(self):
        self.repo.update_settings(
            {
                "autopilot_enabled": True,
                "business_hours_enabled": False,
                "daily_limit": 2,
                "min_delay_sec": 10,
                "max_delay_sec": 10,
                "min_score": 50,
            }
        )
        with patch.object(lead_processor, "db", self.repo):
            l1 = lead_processor.process_and_save_lead(
                {"Name": "Clínica Alfa", "Phone": "(11) 95555-1111", "Category": "Dentista"},
                source="test",
            )
            l2 = lead_processor.process_and_save_lead(
                {"Name": "Clínica Sem WA", "Phone": "(11) 95555-2222", "Category": "Dentista"},
                source="test",
            )

        eng = AutomationEngine()
        with patch("automation.pipeline.db", self.repo), \
             patch("automation.pipeline.get_whatsapp_status", return_value={"connected": True}), \
             patch(
                 "automation.pipeline.send_whatsapp_message",
                 side_effect=[
                     {"ok": True, "jid": "5511955551111@s.whatsapp.net"},
                     {"ok": False, "code": "NO_WHATSAPP", "http_status": 404, "error": "Sem WhatsApp"},
                 ],
             ):
            # 1st tick sends Clínica Alfa
            t1 = eng.run_autopilot_tick(now=1000.0)
            self.assertEqual(t1["action"], "sent")
            self.assertEqual(t1["lead_id"], l1["lead_id"])
            self.assertEqual(self.repo.get_lead_by_id(l1["lead_id"])["message_status"], "sent")
            self.assertEqual(self.repo.count_sent_today(), 1)

            # Prevent duplicate send of already-sent lead
            dup = eng.dispatch_lead(l1["lead_id"])
            self.assertFalse(dup["ok"])

            # 2nd tick (after delay) hits NO_WHATSAPP and marks lead failed
            eng._next_send_at = 0.0
            t2 = eng.run_autopilot_tick(now=2000.0)
            self.assertEqual(t2["action"], "failed")
            self.assertEqual(self.repo.get_lead_by_id(l2["lead_id"])["message_status"], "failed")

            # Requeue failed leads brings it back to queue
            requeued = self.repo.requeue_failed_leads()
            self.assertEqual(requeued, 1)
            self.assertEqual(self.repo.get_lead_by_id(l2["lead_id"])["message_status"], "queued")

            # Incoming positive reply updates lead to 'replied'
            rep = eng.handle_incoming_reply(phone="551155551111", text="Sim, pode enviar a prévia!")
            self.assertTrue(rep["matched"])
            self.assertEqual(rep["status"], "replied")
            lead1 = self.repo.get_lead_by_id(l1["lead_id"])
            self.assertEqual(lead1["message_status"], "replied")
            self.assertEqual(lead1["last_reply_text"], "Sim, pode enviar a prévia!")

            # Incoming opt-out updates lead to 'opt_out'
            rep2 = eng.handle_incoming_reply(phone="5511955552222", text="Não tenho interesse, remover")
            self.assertTrue(rep2["matched"])
            self.assertTrue(rep2["opt_out"])
            self.assertEqual(self.repo.get_lead_by_id(l2["lead_id"])["message_status"], "opt_out")


if __name__ == "__main__":
    unittest.main()
