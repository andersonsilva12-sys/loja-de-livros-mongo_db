import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import (
    ConfigurationError,
    ConnectionFailure,
    OperationFailure,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")
MONGO_URI = os.getenv("MONGO_URI")


def main():
    if not MONGO_URI or "<usuario>" in MONGO_URI:
        print("Erro: configure MONGO_URI no arquivo .env.")
        return 1
    client = None
    try:
        client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
        client.admin.command("ping")
        print("Conectado ao MongoDB Atlas com sucesso!")
        print("Bancos de dados disponíveis:")
        for nome in client.list_database_names():
            print(f"- {nome}")
        return 0
    except OperationFailure as exc:
        print(f"Erro de autenticacao ou permissao no MongoDB: {exc}")
    except ConfigurationError as exc:
        print(f"Erro de configuracao da URI: {exc}")
    except ConnectionFailure as exc:
        print(f"Erro de conexao com o MongoDB Atlas: {exc}")
    except Exception as exc:
        print(f"Erro inesperado ao conectar ao MongoDB: {exc}")
    finally:
        if client is not None:
            client.close()
    return 1


if __name__ == "__main__":
    sys.exit(main())
