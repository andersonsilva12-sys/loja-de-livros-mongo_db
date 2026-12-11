# Loja de Livros com Flask e MongoDB

Aplicacao web de livraria com catalogo paginado, filtros, cadastro e login com senha criptografada, carrinho de compras, pedidos e historico do usuario.

## Tecnologias

- Python 3.8+
- Flask e Flask-WTF
- PyMongo e MongoDB Atlas
- python-dotenv
- bcrypt
- Tailwind CSS

## Estrutura

- `app.py`: ponto de entrada da aplicacao
- `routes.py`: rotas, sessoes e carrinho
- `models.py`: modelos e operacoes MongoDB
- `forms.py`: formularios WTForms
- `templates/`: paginas HTML
- `static/`: CSS, JavaScript e imagens
- `banco/livros.json`: dados de exemplo
- `banco/popula_banco.py`: carga idempotente dos livros
- `banco/teste_conexao.py`: diagnostico da conexao

## Instalacao no Windows

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Linux/macOS:

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
```

## Configuracao do MongoDB Atlas

1. Crie uma conta e um cluster no MongoDB Atlas.
2. Em Database Access, crie um usuario com senha.
3. Em Network Access, autorize o IP usado pela maquina.
4. Use Connect > Drivers para copiar a connection string.
5. Copie `.env.example` para `.env` e configure:

```dotenv
MONGO_URI=mongodb+srv://USUARIO:SENHA@CLUSTER.mongodb.net/livraria?retryWrites=true&w=majority
SECRET_KEY=uma_chave_aleatoria_longa
```

Nunca coloque senha real ou a URI com credenciais no repositorio. O arquivo `.env` esta protegido pelo `.gitignore`.

## Testar e popular

```powershell
python banco/teste_conexao.py
python banco/popula_banco.py
```

Os scripts usam o banco `livraria`. A populacao nao apaga documentos: atualiza ou insere livros pelo campo `isbn`.

## Executar

```powershell
python app.py
```

Acesse `http://127.0.0.1:5000`.
