from decimal import Decimal, InvalidOperation
from datetime import datetime
import os

import bcrypt
from bson.decimal128 import Decimal128
from bson.errors import InvalidId
from bson.objectid import ObjectId
from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError


load_dotenv()
MONGO_URI = os.environ.get("MONGO_URI")
client = None
db = None

if MONGO_URI and "<" not in MONGO_URI and ">" not in MONGO_URI:
    try:
        client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
        db = client.livraria
    except Exception as exc:
        print(f"Erro ao configurar o MongoDB ({type(exc).__name__}); verifique MONGO_URI.")

livros = db.livros if db is not None else None
usuarios = db.usuarios if db is not None else None
pedidos = db.pedidos if db is not None else None


class DatabaseUnavailableError(RuntimeError):
    pass


def _to_objectid(value):
    if isinstance(value, ObjectId):
        return value
    try:
        return ObjectId(str(value)) if value else None
    except (InvalidId, TypeError, ValueError):
        return None


def _require_collection(collection):
    if collection is None:
        raise DatabaseUnavailableError("MongoDB indisponivel; configure MONGO_URI")
    return collection


def _to_decimal128(value):
    try:
        decimal_value = value.to_decimal() if isinstance(value, Decimal128) else Decimal(str(value))
        if not decimal_value.is_finite() or decimal_value < 0:
            raise ValueError("O valor monetario deve ser finito e nao negativo")
        return Decimal128(decimal_value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Valor monetario invalido")


class Livro:
    def __init__(
        self,
        titulo,
        preco,
        categoria,
        tags,
        autores,
        mais_recente_edicao,
        numero_autores,
        data_publicacao,
        editora,
        descricao,
        isbn,
        estoque,
        imagem_capa,
    ):
        self.titulo = titulo
        self.preco = preco
        self.categoria = categoria
        self.tags = tags
        self.autores = autores
        self.mais_recente_edicao = mais_recente_edicao
        self.numero_autores = numero_autores
        self.data_publicacao = data_publicacao
        self.editora = editora
        self.descricao = descricao
        self.isbn = isbn
        self.estoque = estoque
        self.imagem_capa = imagem_capa

    def salvar(self):
        if livros is None:
            raise DatabaseUnavailableError("MongoDB indisponivel; configure MONGO_URI")
        autores = list(self.autores or [])
        estoque = int(self.estoque or 0)
        if estoque < 0:
            raise ValueError("O estoque nao pode ser negativo")
        documento = {
            "titulo": self.titulo,
            "preco": _to_decimal128(self.preco),
            "categoria": self.categoria,
            "tags": list(self.tags or []),
            "autores": list(self.autores or []),
            "mais_recente_edicao": bool(self.mais_recente_edicao),
            "numero_autores": self.numero_autores if self.numero_autores is not None else len(autores),
            "data_publicacao": self.data_publicacao,
            "editora": self.editora,
            "descricao": self.descricao,
            "isbn": self.isbn,
            "estoque": estoque,
            "imagem_capa": getattr(self, "imagem_capa", None),
        }
        id_existente = getattr(self, "_id", None)
        if id_existente:
            oid = _to_objectid(id_existente)
            if oid is None:
                return None
            result = livros.replace_one({"_id": oid}, documento, upsert=False)
            return oid if result.matched_count or result.upserted_id else None
        result = livros.insert_one(documento)
        self._id = result.inserted_id
        return result.inserted_id

    @staticmethod
    def buscar_por_id(id_livro):
        oid = _to_objectid(id_livro)
        if oid is None:
            return None
        return _require_collection(livros).find_one({"_id": oid})

    @staticmethod
    def buscar_todos():
        return list(_require_collection(livros).find())

    @staticmethod
    def buscar_livros(filtros=None, pagina=1, por_pagina=12):
        collection = _require_collection(livros)
        try:
            pagina = max(int(pagina), 1)
            por_pagina = min(max(int(por_pagina), 1), 100)
        except (TypeError, ValueError):
            pagina, por_pagina = 1, 12
        if filtros is not None and not isinstance(filtros, dict):
            raise ValueError("Filtros devem ser informados como um dicionario")
        consulta = filtros or {}
        total = collection.count_documents(consulta)
        resultado = list(
            collection.find(consulta)
            .sort("titulo", 1)
            .skip((pagina - 1) * por_pagina)
            .limit(por_pagina)
        )
        return resultado, total

    @staticmethod
    def categorias_disponiveis():
        return sorted([c for c in _require_collection(livros).distinct("categoria") if c])

    @staticmethod
    def tags_disponiveis():
        collection = _require_collection(livros)
        pipeline = [
            {"$unwind": "$tags"},
            {"$group": {"_id": "$tags"}},
            {"$sort": {"_id": 1}},
        ]
        return [item["_id"] for item in collection.aggregate(pipeline) if item.get("_id")]


class Usuario:
    def __init__(self, nome, email, senha):
        self.nome = nome
        self.email = email
        self.senha = senha  # Importante: criptografar antes de salvar!

    def salvar(self):
        if usuarios is None:
            raise DatabaseUnavailableError("MongoDB indisponivel; configure MONGO_URI")
        email = str(self.email).strip().lower()
        usuarios.create_index("email", unique=True)
        senha = str(self.senha).encode("utf-8")
        if len(senha) > 72:
            raise ValueError("A senha deve ter no maximo 72 bytes em UTF-8")
        documento = {
            "nome": str(self.nome).strip(),
            "email": email,
            "senha": bcrypt.hashpw(senha, bcrypt.gensalt()).decode("utf-8"),
        }
        try:
            return usuarios.insert_one(documento).inserted_id
        except DuplicateKeyError:
            return None

    @staticmethod
    def buscar_por_email(email):
        if not email:
            return None
        return _require_collection(usuarios).find_one({"email": str(email).strip().lower()})

    @staticmethod
    def buscar_por_id(id_usuario):
        oid = _to_objectid(id_usuario)
        if oid is None:
            return None
        return _require_collection(usuarios).find_one({"_id": oid})

    @staticmethod
    def atualizar_senha(id_usuario, senha):
        if usuarios is None:
            raise DatabaseUnavailableError("MongoDB indisponivel; configure MONGO_URI")
        oid = _to_objectid(id_usuario)
        if oid is None:
            return False
        senha_bytes = str(senha).encode("utf-8")
        if len(senha_bytes) > 72:
            raise ValueError("A senha deve ter no maximo 72 bytes em UTF-8")
        senha_hash = bcrypt.hashpw(senha_bytes, bcrypt.gensalt()).decode("utf-8")
        return usuarios.update_one({"_id": oid}, {"$set": {"senha": senha_hash}}).matched_count == 1


class Pedido:
    def __init__(self, id_usuario, livros, data, total, status="pendente"):
        self.id_usuario = id_usuario
        self.livros = livros  # lista de dicionários com id_livro, quantidade, preco
        self.data = data  # data do pedido (ex: datetime.now())
        self.total = total
        self.status = status

    def salvar(self, session=None):
        if pedidos is None:
            raise DatabaseUnavailableError("MongoDB indisponivel; configure MONGO_URI")
        oid_usuario = _to_objectid(self.id_usuario)
        if oid_usuario is None or usuarios is None:
            raise ValueError("Usuario invalido para o pedido")
        if not usuarios.find_one({"_id": oid_usuario}, session=session):
            raise ValueError("Usuario do pedido nao encontrado")
        if not isinstance(self.livros, list) or not self.livros:
            raise ValueError("O pedido precisa conter ao menos um livro")
        itens = []
        for item in self.livros:
            if not isinstance(item, dict):
                raise ValueError("Item de pedido invalido")
            oid_livro = _to_objectid(item.get("id_livro"))
            try:
                quantidade_raw = item.get("quantidade", 0)
                quantidade = int(quantidade_raw)
                if Decimal(str(quantidade_raw)) != quantidade:
                    raise ValueError("Quantidade de livro invalida")
            except (InvalidOperation, TypeError, ValueError):
                raise ValueError("Quantidade de livro invalida")
            if oid_livro is None or quantidade <= 0 or livros is None:
                raise ValueError("Item de pedido invalido")
            livro = livros.find_one({"_id": oid_livro}, session=session)
            if not livro:
                raise ValueError("Livro do pedido nao encontrado")
            if "preco" not in item:
                raise ValueError("Item de pedido sem preco")
            itens.append({
                "id_livro": oid_livro,
                "titulo": item.get("titulo") or livro.get("titulo", ""),
                "quantidade": quantidade,
                "preco": _to_decimal128(item["preco"]),
            })
        try:
            total_decimal = self.total.to_decimal() if isinstance(self.total, Decimal128) else Decimal(str(self.total))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("Total do pedido invalido")
        soma_itens = sum((item["preco"].to_decimal() * item["quantidade"] for item in itens), Decimal("0"))
        if not isinstance(self.data, datetime) or not total_decimal.is_finite() or total_decimal != soma_itens:
            raise ValueError("Data ou total do pedido invalido")
        documento = {
            "id_usuario": oid_usuario,
            "livros": itens,
            "data": self.data,
            "total": _to_decimal128(total_decimal),
            "status": self.status,
        }
        return pedidos.insert_one(documento, session=session).inserted_id

    @staticmethod
    def buscar_por_usuario(id_usuario):
        oid = _to_objectid(id_usuario)
        if oid is None:
            return []
        return list(_require_collection(pedidos).find({"id_usuario": oid}).sort("data", -1))

    @staticmethod
    def buscar_por_id(id_pedido):
        oid = _to_objectid(id_pedido)
        if oid is None:
            return None
        return _require_collection(pedidos).find_one({"_id": oid})
