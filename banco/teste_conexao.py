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
    if not MONGO_URI or "<" in MONGO_URI or ">" in MONGO_URI:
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
    except OperationFailure:
        print("Erro de autenticacao ou permissao no MongoDB.")
    except ConfigurationError:
        print("Erro de configuracao da URI MongoDB.")
    except ConnectionFailure:
        print("Erro de conexao com o MongoDB Atlas.")
    except Exception as exc:
        print(f"Erro inesperado ao conectar ao MongoDB ({type(exc).__name__}).")
    finally:
        if client is not None:
            client.close()
    return 1


if __name__ == "__main__":
    sys.exit(main())
