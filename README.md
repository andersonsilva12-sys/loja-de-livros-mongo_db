# Loja de Livros — Flask e MongoDB Atlas

Aplicacao academica de livraria com catalogo pesquisavel, filtros, contas de usuario, carrinho e registro de pedidos. O fluxo valida o estoque e usa transacoes MongoDB quando a topologia permite.

## Tecnologias

- Python 3.8+
- Flask, Flask-WTF e WTForms
- PyMongo e MongoDB Atlas
- python-dotenv
- bcrypt
- Tailwind CSS e JavaScript

## Estrutura do projeto

- `app.py`: inicializa o servidor Flask.
- `routes.py`: rotas HTTP, autenticacao, busca, carrinho e pedidos.
- `models.py`: persistencia e consultas das classes Livro, Usuario e Pedido.
- `forms.py`: formularios e validacoes, incluindo protecao CSRF.
- `templates/` e `static/`: interface, estilos, imagens e scripts.
- `banco/livros.json`: livros de exemplo.
- `banco/teste_conexao.py`: teste da conectividade MongoDB.
- `banco/popula_banco.py`: carga idempotente por ISBN; nao apaga documentos.
- `tests/`: testes unitarios e de rotas com doubles/mocks, sem usar o Atlas.

## Instalacao

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Configurar MongoDB Atlas e `.env`

1. Crie um cluster Atlas, um usuario de banco e permita o IP da maquina em Network Access.
2. No Atlas escolha **Connect > Drivers** e copie sua URI.
3. Na raiz do projeto copie `.env.example` para `.env`.
4. Preencha `MONGO_URI` com a URI real do cluster, usando `livraria` como nome do banco.
5. Gere uma chave Flask e preencha `SECRET_KEY`. No PowerShell:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Exemplo de formato, sem credenciais utilizaveis:

```dotenv
MONGO_URI=mongodb+srv://USUARIO:SENHA@CLUSTER.mongodb.net/livraria?retryWrites=true&w=majority
SECRET_KEY=COLE_A_CHAVE_ALEATORIA_GERADA
FLASK_ENV=development
FLASK_DEBUG=0
```

A aplicacao nao inicia sem `SECRET_KEY` adequada. O `.env` e ignorado pelo Git; nao versione sua URI nem senha. `FLASK_DEBUG=1` habilita debug apenas fora de `FLASK_ENV=production`.

## Testar conexao e carregar livros

```powershell
python banco/teste_conexao.py
python banco/popula_banco.py
```

O script de carga faz upsert pelo ISBN e preserva documentos nao listados no JSON. A carga nao e executada automaticamente.

## Executar e usar

```powershell
python app.py
```

Acesse `http://127.0.0.1:5000`. O catalogo oferece busca, faixa de preco decimal, categoria, inclusao/exclusao de tags, edicao recente, quantidade de autores e paginacao. Cadastre uma conta para finalizar compras e consultar pedidos; senhas sao armazenadas como hashes bcrypt. As rotas POST usam protecao CSRF.

Os pedidos sao registrados como pendentes. Integracao de pagamento, cobranca e entrega nao fazem parte deste projeto.

## Recuperacao de senha por e-mail

Para habilitar a recuperacao, configure no `.env` as variaveis `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_DEFAULT_SENDER` e `APP_BASE_URL` com um servidor SMTP real e a URL publica da aplicacao (porta 587 com STARTTLS). Sem essa configuracao, o sistema informa que o servico esta indisponivel e nao simula o envio. Tokens sao armazenados como hash e expiram em 30 minutos.

## Testes

```powershell
python -m unittest discover -s tests -v
```

Os testes mockam o MongoDB e nao acessam nem alteram o Atlas. Para testar uma conexao real, configure o `.env` e execute `banco/teste_conexao.py`.

Em topologias sem suporte a transacoes, a finalizacao usa decrementos condicionais de estoque e tenta reverter reservas se o registro do pedido falhar. Esse modo evita estoque negativo; como nao ha transacao distribuida nesse fallback, uma falha de rede durante a compensacao pode exigir intervencao operacional.
