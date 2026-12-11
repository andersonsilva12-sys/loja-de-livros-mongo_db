from decimal import Decimal, InvalidOperation
import os

import bcrypt
from bson.decimal128 import Decimal128
from bson.errors import InvalidId
from bson.objectid import ObjectId
from dotenv import load_dotenv
from pymongo import MongoClient


load_dotenv()
MONGO_URI = os.environ.get("MONGO_URI")
client = None
db = None

if MONGO_URI:
    try:
        client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
        db = client.livraria
    except Exception as exc:
        print(f"Erro ao configurar a conexao com MongoDB: {exc}")

livros = db.livros if db is not None else None
usuarios = db.usuarios if db is not None else None
pedidos = db.pedidos if db is not None else None


def _to_objectid(value):
    if isinstance(value, ObjectId):
        return value
    try:
        return ObjectId(str(value)) if value else None
    except (InvalidId, TypeError, ValueError):
        return None


def _to_decimal128(value):
    if isinstance(value, Decimal128):
        return value
    try:
        return Decimal128(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal128(Decimal("0"))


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
            raise RuntimeError("MONGO_URI nao configurada")
        documento = {
            "titulo": self.titulo,
            "preco": _to_decimal128(self.preco),
            "categoria": self.categoria,
            "tags": list(self.tags or []),
            "autores": list(self.autores or []),
            "mais_recente_edicao": bool(self.mais_recente_edicao),
            "numero_autores": self.numero_autores or len(list(self.autores or [])),
            "data_publicacao": self.data_publicacao,
            "editora": self.editora,
            "descricao": self.descricao,
            "isbn": self.isbn,
            "estoque": int(self.estoque or 0),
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
        if livros is None:
            return None
        oid = _to_objectid(id_livro)
        if oid is None:
            return None
        try:
            return livros.find_one({"_id": oid})
        except Exception:
            return None

    @staticmethod
    def buscar_todos():
        if livros is None:
            return []
        try:
            return list(livros.find())
        except Exception:
            return []

    @staticmethod
    def buscar_livros(filtros=None, pagina=1, por_pagina=12):
        if livros is None:
            return [], 0
        try:
            pagina = max(int(pagina), 1)
            por_pagina = max(int(por_pagina), 1)
        except (TypeError, ValueError):
            pagina, por_pagina = 1, 12
        consulta = filtros if isinstance(filtros, dict) else {}
        try:
            total = livros.count_documents(consulta)
            resultado = list(
                livros.find(consulta)
                .sort("titulo", 1)
                .skip((pagina - 1) * por_pagina)
                .limit(por_pagina)
            )
            return resultado, total
        except Exception:
            return [], 0

    @staticmethod
    def categorias_disponiveis():
        if livros is None:
            return []
        try:
            return sorted([c for c in livros.distinct("categoria") if c])
        except Exception:
            return []

    @staticmethod
    def tags_disponiveis():
        if livros is None:
            return []
        try:
            pipeline = [
                {"$unwind": "$tags"},
                {"$group": {"_id": "$tags"}},
                {"$sort": {"_id": 1}},
            ]
            return [item["_id"] for item in livros.aggregate(pipeline) if item.get("_id")]
        except Exception:
            return []


class Usuario:
    def __init__(self, nome, email, senha):
        self.nome = nome
        self.email = email
        self.senha = senha  # Importante: criptografar antes de salvar!

    def salvar(self):
        if usuarios is None:
            raise RuntimeError("MONGO_URI nao configurada")
        email = str(self.email).strip().lower()
        if usuarios.find_one({"email": email}):
            return None
        documento = {
            "nome": str(self.nome).strip(),
            "email": email,
            "senha": bcrypt.hashpw(str(self.senha).encode("utf-8"), bcrypt.gensalt()).decode("utf-8"),
        }
        try:
            return usuarios.insert_one(documento).inserted_id
        except Exception:
            raise

    @staticmethod
    def buscar_por_email(email):
        if usuarios is None or not email:
            return None
        try:
            return usuarios.find_one({"email": str(email).strip().lower()})
        except Exception:
            return None

    @staticmethod
    def buscar_por_id(id_usuario):
        if usuarios is None:
            return None
        oid = _to_objectid(id_usuario)
        if oid is None:
            return None
        try:
            return usuarios.find_one({"_id": oid})
        except Exception:
            return None


class Pedido:
    def __init__(self, id_usuario, livros, data, total, status="pendente"):
        self.id_usuario = id_usuario
        self.livros = livros  # lista de dicionários com id_livro, quantidade, preco
        self.data = data  # data do pedido (ex: datetime.now())
        self.total = total
        self.status = status

    def salvar(self):
        if pedidos is None:
            raise RuntimeError("MONGO_URI nao configurada")
        oid_usuario = _to_objectid(self.id_usuario)
        if oid_usuario is None:
            return None
        itens = []
        for item in self.livros:
            itens.append({
                "id_livro": _to_objectid(item.get("id_livro")),
                "titulo": item.get("titulo", ""),
                "quantidade": int(item.get("quantidade", 1)),
                "preco": _to_decimal128(item.get("preco", 0)),
            })
        documento = {
            "id_usuario": oid_usuario,
            "livros": itens,
            "data": self.data,
            "total": _to_decimal128(self.total),
            "status": self.status,
        }
        return pedidos.insert_one(documento).inserted_id

    @staticmethod
    def buscar_por_usuario(id_usuario):
        if pedidos is None:
            return []
        oid = _to_objectid(id_usuario)
        if oid is None:
            return []
        try:
            return list(pedidos.find({"id_usuario": oid}).sort("data", -1))
        except Exception:
            return []

    @staticmethod
    def buscar_por_id(id_pedido):
        if pedidos is None:
            return None
        oid = _to_objectid(id_pedido)
        if oid is None:
            return None
        try:
            return pedidos.find_one({"_id": oid})
        except Exception:
            return None
