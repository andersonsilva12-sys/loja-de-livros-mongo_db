import os
import hashlib
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch

os.environ["SECRET_KEY"] = "unit-test-secret-key-that-is-long-enough"

import bcrypt
from bson.decimal128 import Decimal128
from bson.objectid import ObjectId
from pymongo.errors import DuplicateKeyError

import models
import routes
from banco import teste_conexao
from models import Livro, Pedido, Usuario, _to_decimal128, _to_objectid


class FakeCursor:
    def __init__(self, documents):
        self.documents = list(documents)
        self.skip_count = 0
        self.limit_count = None

    def sort(self, *args, **kwargs):
        return self

    def skip(self, amount):
        self.skip_count = amount
        return self

    def limit(self, amount):
        self.limit_count = amount
        return self

    def __iter__(self):
        documents = self.documents[self.skip_count:]
        if self.limit_count is not None:
            documents = documents[:self.limit_count]
        return iter(documents)


class FakeCollection:
    def __init__(self, documents=None):
        self.documents = list(documents or [])
        self.inserted = []
        self.last_filter = None
        self.last_update = None
        self.cursor = FakeCursor(self.documents)
        self.total = len(self.documents)

    def create_index(self, *args, **kwargs):
        self.index_args = (args, kwargs)
        return "index"

    def insert_one(self, document, **kwargs):
        self.inserted.append(document)
        return type("InsertResult", (), {"inserted_id": ObjectId()})()

    def find_one(self, query, **kwargs):
        for document in self.documents:
            if all(document.get(key) == value for key, value in query.items()):
                return document
        return None

    def find(self, query=None, **kwargs):
        self.last_filter = query
        self.cursor = FakeCursor(self.documents)
        return self.cursor

    def count_documents(self, query):
        self.last_filter = query
        return self.total

    def distinct(self, field):
        return sorted({document.get(field) for document in self.documents if document.get(field)})

    def aggregate(self, pipeline):
        values = {tag for document in self.documents for tag in document.get("tags", [])}
        return [{"_id": tag} for tag in sorted(values)]

    def update_one(self, query, update, **kwargs):
        self.last_filter = query
        self.last_update = update
        document = self.find_one({"_id": query["_id"]})
        if document is None:
            return type("UpdateResult", (), {"matched_count": 0})()
        if "estoque" in query and document.get("estoque", 0) < query["estoque"]["$gte"]:
            return type("UpdateResult", (), {"matched_count": 0})()
        document["estoque"] += update["$inc"]["estoque"]
        return type("UpdateResult", (), {"matched_count": 1})()


class FakeDatabase:
    def __init__(self):
        self.books = FakeCollection()
        self.users = FakeCollection()
        self.orders = FakeCollection()

    @property
    def livros(self):
        return self.books


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.user_id = ObjectId()
        self.book_id = ObjectId()
        self.user = {"_id": self.user_id, "email": "ana@example.com"}
        self.book = {
            "_id": self.book_id,
            "titulo": "Livro",
            "preco": Decimal128("12.35"),
            "estoque": 10,
        }
        self.users = FakeCollection([self.user])
        self.books = FakeCollection([self.book])
        self.orders = FakeCollection()
        self.patches = [
            patch.object(models, "usuarios", self.users),
            patch.object(models, "livros", self.books),
            patch.object(models, "pedidos", self.orders),
        ]
        for active_patch in self.patches:
            active_patch.start()
            self.addCleanup(active_patch.stop)

    def test_objectid_and_decimal_conversion(self):
        self.assertEqual(_to_objectid(str(self.book_id)), self.book_id)
        self.assertEqual(_to_objectid(self.book_id), self.book_id)
        self.assertIsNone(_to_objectid("not-an-object-id"))
        self.assertEqual(_to_decimal128("12.35").to_decimal(), Decimal("12.35"))
        with self.assertRaises(ValueError):
            _to_decimal128("-1")

    def test_user_password_is_hashed_and_email_normalized(self):
        saved_id = Usuario("Ana", " Ana@Example.com ", "senha-segura").salvar()
        saved = self.users.inserted[0]
        self.assertIsNotNone(saved_id)
        self.assertEqual(saved["email"], "ana@example.com")
        self.assertTrue(bcrypt.checkpw(b"senha-segura", saved["senha"].encode()))
        self.assertNotEqual(saved["senha"], "senha-segura")
        self.assertEqual(self.users.index_args[1]["unique"], True)

    def test_duplicate_user_is_rejected_by_unique_index(self):
        self.users.insert_one = lambda *args, **kwargs: (_ for _ in ()).throw(DuplicateKeyError("duplicate"))
        self.assertIsNone(Usuario("Ana", "ana@example.com", "senha").salvar())

    def test_user_lookup_normalizes_email_and_id(self):
        self.assertEqual(Usuario.buscar_por_email(" ANA@EXAMPLE.COM "), self.user)
        self.assertEqual(Usuario.buscar_por_id(str(self.user_id)), self.user)
        self.assertIsNone(Usuario.buscar_por_id("invalid"))

    def test_book_id_all_books_filters_and_pagination(self):
        self.assertEqual(Livro.buscar_por_id(str(self.book_id)), self.book)
        self.assertIsNone(Livro.buscar_por_id("invalid"))
        self.assertEqual(Livro.buscar_todos(), [self.book])
        self.books.total = 30
        docs, total = Livro.buscar_livros({"categoria": "Romance"}, pagina=2, por_pagina=12)
        self.assertEqual(total, 30)
        self.assertEqual(self.books.last_filter, {"categoria": "Romance"})
        self.assertEqual(self.books.cursor.skip_count, 12)
        self.assertEqual(self.books.cursor.limit_count, 12)

    def test_book_facets_are_unique(self):
        self.books.documents.extend([
            {"categoria": "Romance", "tags": ["romance", "ficcao"]},
            {"categoria": "Drama", "tags": ["romance"]},
        ])
        self.assertEqual(Livro.categorias_disponiveis(), ["Drama", "Romance"])
        self.assertEqual(Livro.tags_disponiveis(), ["ficcao", "romance"])

    def test_order_insert_and_lookup_validate_references_and_amounts(self):
        order = Pedido(
            str(self.user_id),
            [{"id_livro": str(self.book_id), "titulo": "Livro", "quantidade": 2, "preco": Decimal("12.35")}],
            datetime(2026, 1, 1, tzinfo=timezone.utc),
            Decimal("24.70"),
        )
        order_id = order.salvar()
        saved = self.orders.inserted[0]
        self.assertIsNotNone(order_id)
        self.assertEqual(saved["id_usuario"], self.user_id)
        self.assertEqual(saved["livros"][0]["id_livro"], self.book_id)
        self.assertEqual(saved["total"].to_decimal(), Decimal("24.70"))
        self.assertEqual(Pedido.buscar_por_usuario(str(self.user_id)), [])
        self.assertIsNone(Pedido.buscar_por_id("invalid"))

    def test_order_rejects_empty_or_inconsistent_items(self):
        with self.assertRaises(ValueError):
            Pedido(self.user_id, [], datetime(2026, 1, 1, tzinfo=timezone.utc), Decimal("0")).salvar()
        with self.assertRaises(ValueError):
            Pedido(
                self.user_id,
                [{"id_livro": self.book_id, "quantidade": 1, "preco": Decimal("12.35")}],
                datetime(2026, 1, 1, tzinfo=timezone.utc),
                Decimal("10"),
            ).salvar()


class RouteTests(unittest.TestCase):
    def setUp(self):
        routes.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.client = routes.app.test_client()

    def test_public_routes_render(self):
        with patch.object(Livro, "buscar_todos", return_value=[]), \
             patch.object(Livro, "buscar_livros", return_value=([], 0)), \
             patch.object(Livro, "categorias_disponiveis", return_value=[]), \
             patch.object(Livro, "tags_disponiveis", return_value=[]):
            self.assertEqual(self.client.get("/").status_code, 200)
            self.assertEqual(self.client.get("/buscar").status_code, 200)
            self.assertEqual(self.client.get("/carrinho").status_code, 200)

    def test_database_failure_returns_service_unavailable_and_secure_session_defaults(self):
        routes.app.config.update(
            WTF_CSRF_ENABLED=True,
            SESSION_COOKIE_HTTPONLY=True,
            SESSION_COOKIE_SAMESITE="Lax",
        )
        with patch.object(Livro, "buscar_todos", side_effect=models.DatabaseUnavailableError()):
            response = self.client.get("/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertTrue(routes.app.config["WTF_CSRF_ENABLED"])
        self.assertTrue(routes.app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(routes.app.config["SESSION_COOKIE_SAMESITE"], "Lax")

    def test_search_filters_and_pagination_preserve_query(self):
        with patch.object(Livro, "buscar_livros", return_value=([], 13)) as search, \
             patch.object(Livro, "categorias_disponiveis", return_value=["Romance"]), \
             patch.object(Livro, "tags_disponiveis", return_value=["ficção"]):
            response = self.client.get(
                "/buscar?pagina=1&nome=Dom+Quixote&preco_min=12%2C50&preco_max=50.75"
                "&categorias=Romance&categoria_tipo=excluir&tags_include=romance"
                "&tags_exclude=terror&mais_recente=on&num_autores=3"
            )
        filtros = search.call_args.args[0]
        self.assertEqual(filtros["titulo"]["$regex"], "Dom\\ Quixote")
        self.assertEqual(filtros["preco"]["$gte"].to_decimal(), Decimal("12.50"))
        self.assertEqual(filtros["preco"]["$lte"].to_decimal(), Decimal("50.75"))
        self.assertEqual(filtros["categoria"], {"$nin": ["Romance"]})
        self.assertEqual(filtros["tags"], {"$all": ["romance"], "$nin": ["terror"]})
        self.assertIn(
            {"numero_autores": {"$gte": 3}},
            filtros["$or"],
        )
        self.assertIn(b"nome=Dom", response.data)
        self.assertEqual(response.status_code, 200)

    def test_login_checks_hash_and_csrf_is_required_by_default(self):
        routes.app.config["WTF_CSRF_ENABLED"] = True
        response = self.client.post("/login", data={"email": "ana@example.com", "senha": "secret123"})
        self.assertEqual(response.status_code, 400)
        routes.app.config["WTF_CSRF_ENABLED"] = False
        password_hash = bcrypt.hashpw(b"secret123", bcrypt.gensalt()).decode()
        with patch.object(Usuario, "buscar_por_email", return_value={"_id": ObjectId(), "senha": password_hash}):
            response = self.client.post("/login", data={"email": "ana@example.com", "senha": "wrongpass"})
            self.assertEqual(response.status_code, 200)
            response = self.client.post("/login", data={"email": "ana@example.com", "senha": "secret123"})
            self.assertEqual(response.status_code, 302)

    def test_checkout_decrements_stock_and_clears_cart_only_after_success(self):
        book_id = ObjectId()
        user_id = ObjectId()
        book = {"_id": book_id, "titulo": "Livro", "preco": Decimal128("10.25"), "estoque": 3}
        stock = FakeCollection([book])
        with patch.object(routes, "mongo_client", None), \
             patch.object(routes, "livros_collection", stock), \
             patch.object(Usuario, "buscar_por_id", return_value={"_id": user_id}), \
             patch.object(Pedido, "salvar", return_value=ObjectId()) as save_order:
            with self.client.session_transaction() as browser_session:
                browser_session["user_id"] = str(user_id)
                browser_session["cart"] = {str(book_id): 2}
            response = self.client.post("/carrinho/finalizar")
            self.assertEqual(response.status_code, 302)
            self.assertEqual(book["estoque"], 1)
            self.assertEqual(save_order.call_args.kwargs["session"], None)
            with self.client.session_transaction() as browser_session:
                self.assertEqual(browser_session["cart"], {})

    def test_checkout_preserves_cart_when_stock_is_insufficient(self):
        book_id = ObjectId()
        user_id = ObjectId()
        book = {"_id": book_id, "titulo": "Livro", "preco": Decimal128("10.25"), "estoque": 1}
        stock = FakeCollection([book])
        with patch.object(routes, "mongo_client", None), \
             patch.object(routes, "livros_collection", stock), \
             patch.object(Usuario, "buscar_por_id", return_value={"_id": user_id}):
            with self.client.session_transaction() as browser_session:
                browser_session["user_id"] = str(user_id)
                browser_session["cart"] = {str(book_id): 2}
            response = self.client.post("/carrinho/finalizar")
            self.assertEqual(response.status_code, 302)
            self.assertEqual(book["estoque"], 1)
            with self.client.session_transaction() as browser_session:
                self.assertEqual(browser_session["cart"], {str(book_id): 2})

    def test_checkout_restores_stock_when_order_insert_fails(self):
        book_id = ObjectId()
        user_id = ObjectId()
        book = {"_id": book_id, "titulo": "Livro", "preco": Decimal128("10.25"), "estoque": 2}
        stock = FakeCollection([book])
        with patch.object(routes, "mongo_client", None), \
             patch.object(routes, "livros_collection", stock), \
             patch.object(Usuario, "buscar_por_id", return_value={"_id": user_id}), \
             patch.object(Pedido, "salvar", side_effect=RuntimeError("insert failed")):
            with self.client.session_transaction() as browser_session:
                browser_session["user_id"] = str(user_id)
                browser_session["cart"] = {str(book_id): 1}
            self.client.post("/carrinho/finalizar")
            self.assertEqual(book["estoque"], 2)
            with self.client.session_transaction() as browser_session:
                self.assertEqual(browser_session["cart"], {str(book_id): 1})

    def test_password_recovery_does_not_claim_email_was_sent_without_smtp(self):
        with patch.object(routes, "email_smtp_configurado", return_value=False):
            response = self.client.post(
                "/recuperar-senha",
                data={"email": "ana@example.com"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("configure o SMTP", response.get_data(as_text=True))

    def test_password_recovery_emails_a_link_and_stores_only_token_hash(self):
        class FakeTokens:
            def __init__(self):
                self.inserted = []
                self.indexes = []

            def create_index(self, *args, **kwargs):
                self.indexes.append((args, kwargs))

            def insert_one(self, document):
                self.inserted.append(document)

        fake_tokens = FakeTokens()
        fake_db = type("FakeDB", (), {"reset_tokens": fake_tokens})()
        user = {"_id": ObjectId(), "email": "ana@example.com"}
        with patch.object(routes, "db", fake_db), \
             patch.object(routes, "email_smtp_configurado", return_value=True), \
             patch.object(Usuario, "buscar_por_email", return_value=user), \
             patch.object(routes, "enviar_email_recuperacao") as send_email, \
             patch.dict(os.environ, {"APP_BASE_URL": "https://livraria.example.org"}):
            response = self.client.post(
                "/recuperar-senha",
                data={"email": "ana@example.com"},
            )
        self.assertEqual(response.status_code, 302)
        stored = fake_tokens.inserted[0]
        self.assertEqual(stored["user_id"], user["_id"])
        self.assertEqual(len(stored["token_hash"]), 64)
        self.assertNotIn(stored["token_hash"], send_email.call_args.args[1])
        self.assertIn("https://livraria.example.org/redefinir-senha/", send_email.call_args.args[1])
        self.assertEqual(len(fake_tokens.indexes), 2)

    def test_password_reset_updates_hash_and_invalidates_token(self):
        token = "one-time-reset-token"
        token_document = {
            "_id": ObjectId(),
            "user_id": ObjectId(),
            "token_hash": hashlib.sha256(token.encode()).hexdigest(),
            "expires_at": datetime.now(timezone.utc),
        }

        class FakeTokens:
            def __init__(self):
                self.deleted = None

            def find_one(self, query):
                self.query = query
                return token_document

            def delete_one(self, query):
                self.deleted = query
                return type("DeleteResult", (), {"deleted_count": 1})()

            def delete_many(self, query):
                self.deleted_user_tokens = query

        fake_tokens = FakeTokens()
        fake_db = type("FakeDB", (), {"reset_tokens": fake_tokens})()
        with patch.object(routes, "db", fake_db), \
             patch.object(Usuario, "atualizar_senha", return_value=True) as update_password:
            response = self.client.post(
                "/redefinir-senha/" + token,
                data={"senha": "nova-senha-segura", "confirmar_senha": "nova-senha-segura"},
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(update_password.call_args.args[0], token_document["user_id"])
        self.assertEqual(fake_tokens.deleted["_id"], token_document["_id"])
        self.assertIn("$gt", fake_tokens.deleted["expires_at"])
        self.assertEqual(fake_tokens.deleted_user_tokens, {"user_id": token_document["user_id"]})


class DatabaseScriptTests(unittest.TestCase):
    def test_connection_script_checks_ping_lists_databases_and_closes(self):
        class FakeMongoClient:
            def __init__(self):
                self.admin = self
                self.closed = False

            def command(self, name):
                self.command_name = name

            def list_database_names(self):
                return ["livraria"]

            def close(self):
                self.closed = True

        fake_client = FakeMongoClient()
        with patch.object(teste_conexao, "MONGO_URI", "mongodb://fake"), \
             patch.object(teste_conexao, "MongoClient", return_value=fake_client):
            self.assertEqual(teste_conexao.main(), 0)
        self.assertEqual(fake_client.command_name, "ping")
        self.assertTrue(fake_client.closed)

    def test_populate_script_upserts_without_deleting_existing_books(self):
        from banco import popula_banco

        class FakeBooks:
            def __init__(self):
                self.upserts = []

            def update_one(self, query, update, upsert):
                self.upserts.append((query, update, upsert))
                return type("UpdateResult", (), {"upserted_id": ObjectId(), "modified_count": 0})()

        class FakeDatabase:
            def __init__(self, collection):
                self.livros = collection

        class FakeMongoClient:
            def __init__(self, uri, **kwargs):
                self.admin = self
                self.collection = FakeBooks()
                self.livraria = FakeDatabase(self.collection)
                self.closed = False

            def command(self, name):
                self.command_name = name

            def close(self):
                self.closed = True

        clients = []

        def fake_client(uri, **kwargs):
            client = FakeMongoClient(uri, **kwargs)
            clients.append(client)
            return client

        with patch.object(popula_banco, "MONGO_URI", "mongodb://fake"), \
             patch.object(popula_banco, "MongoClient", side_effect=fake_client):
            self.assertEqual(popula_banco.main(), 0)
        self.assertGreater(len(clients[0].collection.upserts), 0)
        self.assertTrue(all(call[2] is True for call in clients[0].collection.upserts))
        self.assertTrue(clients[0].closed)


if __name__ == "__main__":
    unittest.main()
