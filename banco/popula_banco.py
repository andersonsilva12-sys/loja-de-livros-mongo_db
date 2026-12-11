import json
import os
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from bson.decimal128 import Decimal128
from dotenv import load_dotenv
from pymongo import MongoClient


PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")
MONGO_URI = os.getenv("MONGO_URI")


def parse_date(date_str):
    try:
        return datetime.strptime(date_str, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def main():
    if not MONGO_URI or "<usuario>" in MONGO_URI:
        print("Erro: configure MONGO_URI no arquivo .env.")
        return 1
    json_path = Path(__file__).resolve().parent / "livros.json"
    with json_path.open("r", encoding="utf-8") as file:
        livros = json.load(file)

    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
    try:
        client.admin.command("ping")
        collection = client.livraria.livros
        inseridos = atualizados = 0
        for livro in livros:
            autores = livro.get("autores") or []
            documento = {
                "id": livro["id"],
                "titulo": livro["titulo"],
                "preco": Decimal128(Decimal(str(livro["preco"]))),
                "categoria": livro["categoria"],
                "tags": livro["tags"],
                "autores": autores,
                "mais_recente_edicao": livro.get("mais_recente_edicao", False),
                "numero_autores": len(autores),
                "data_publicacao": parse_date(livro["data_publicacao"]),
                "editora": livro["editora"],
                "descricao": livro["descricao"],
                "isbn": livro["isbn"],
                "estoque": int(livro["estoque"]),
            }
            resultado = collection.update_one(
                {"isbn": livro["isbn"]},
                {"$set": documento},
                upsert=True,
            )
            if resultado.upserted_id is not None:
                inseridos += 1
            elif resultado.modified_count:
                atualizados += 1
        print(f"Banco populado sem apagar dados existentes: {inseridos} inseridos, {atualizados} atualizados.")
        return 0
    except Exception as exc:
        print(f"Erro ao popular o banco: {exc}")
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
