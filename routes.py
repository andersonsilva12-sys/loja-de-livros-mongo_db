from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import os
import re
import secrets
import smtplib
from email.message import EmailMessage
from urllib.parse import urlparse

import bcrypt
from bson import Decimal128
from dotenv import load_dotenv
from flask import Flask, current_app, render_template, request, redirect, url_for, flash, session
from flask_wtf.csrf import CSRFProtect
from forms import (
    LoginForm,
    CadastroForm,
    ContatoForm,
    BuscaForm,
    RecoveryPasswordForm,
    RedefinirSenhaForm,
)
from models import (
    Livro,
    Usuario,
    Pedido,
    db,
    livros as livros_collection,
    client as mongo_client,
    _to_objectid,
    DatabaseUnavailableError,
)
from pymongo.errors import OperationFailure, PyMongoError

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

app = Flask(__name__)
secret_key = os.environ.get("SECRET_KEY", "")
if len(secret_key) < 32 or any(
    marker in secret_key.lower() for marker in ("gere_", "troque", "placeholder", "change_me")
):
    raise RuntimeError("Defina uma SECRET_KEY aleatoria com ao menos 32 caracteres no .env")
app.config.update(
    SECRET_KEY=secret_key,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("FLASK_ENV", "").lower() == "production",
    SESSION_COOKIE_DOMAIN=None,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    WTF_CSRF_ENABLED=True,
)
csrf = CSRFProtect(app)


@app.errorhandler(DatabaseUnavailableError)
@app.errorhandler(PyMongoError)
def database_unavailable(error):
    current_app.logger.error("MongoDB indisponivel (%s).", type(error).__name__)
    return render_template("service_unavailable.html"), 503


@app.after_request
def security_response_headers(response):
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.endpoint == "redefinir_senha":
        response.headers["Cache-Control"] = "no-store"
    return response


def decimal_para_decimal(value):
    try:
        amount = value.to_decimal() if isinstance(value, Decimal128) else Decimal(str(value))
        if not amount.is_finite():
            raise ValueError("Valor monetario invalido")
        return amount
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Valor monetario invalido")


def parse_preco(value):
    if not value:
        return None
    try:
        normalized = str(value).strip().replace(",", ".")
        amount = Decimal(normalized)
        if not amount.is_finite() or amount < 0:
            return None
        return amount
    except (InvalidOperation, TypeError, ValueError):
        return None


def email_smtp_configurado():
    required = (
        "MAIL_SERVER",
        "MAIL_PORT",
        "MAIL_USERNAME",
        "MAIL_PASSWORD",
        "MAIL_DEFAULT_SENDER",
        "APP_BASE_URL",
    )
    values = [os.getenv(name, "").strip() for name in required]
    placeholders = ("example.com", "senha_de_aplicativo", "usuario@example.com")
    if not all(values) or any(
        marker in value.lower() for value in values for marker in placeholders
    ):
        return False
    parsed_url = urlparse(os.getenv("APP_BASE_URL", ""))
    valid_scheme = parsed_url.scheme == "https" if os.getenv("FLASK_ENV", "").lower() == "production" else parsed_url.scheme in ("http", "https")
    return (
        valid_scheme
        and bool(parsed_url.hostname)
        and not parsed_url.username
        and not parsed_url.password
        and not parsed_url.query
        and not parsed_url.fragment
    )


def enviar_email_recuperacao(destinatario, link):
    mensagem = EmailMessage()
    mensagem["Subject"] = "Redefinicao de senha - Livraria Online"
    mensagem["From"] = os.environ["MAIL_DEFAULT_SENDER"]
    mensagem["To"] = destinatario
    mensagem.set_content(
        "Recebemos um pedido para redefinir sua senha. "
        "Acesse o link abaixo nos proximos 30 minutos:\n\n" + link
    )
    with smtplib.SMTP(os.environ["MAIL_SERVER"], int(os.environ["MAIL_PORT"]), timeout=15) as smtp:
        smtp.starttls()
        smtp.login(os.environ["MAIL_USERNAME"], os.environ["MAIL_PASSWORD"])
        smtp.send_message(mensagem)


def _processar_compra(carrinho, id_usuario, mongo_session=None):
    reservados = []
    itens_pedido = []
    total = Decimal("0")
    try:
        for id_livro, quantidade_raw in carrinho.items():
            try:
                quantidade = int(quantidade_raw)
            except (TypeError, ValueError):
                raise ValueError("Quantidade inválida no carrinho.")
            if quantidade <= 0:
                raise ValueError("Quantidade inválida no carrinho.")
            oid_livro = _to_objectid(id_livro)
            if oid_livro is None:
                raise ValueError("Um livro do carrinho não é válido.")
            livro = livros_collection.find_one({"_id": oid_livro}, session=mongo_session)
            if not livro:
                raise ValueError("Um livro do carrinho não está mais disponível.")
            if int(livro.get("estoque", 0) or 0) < quantidade:
                raise ValueError(f"Estoque insuficiente para {livro.get('titulo', 'um livro')}.")
            resultado = livros_collection.update_one(
                {"_id": oid_livro, "estoque": {"$gte": quantidade}},
                {"$inc": {"estoque": -quantidade}},
                session=mongo_session,
            )
            if resultado.matched_count != 1:
                raise ValueError(f"Estoque insuficiente para {livro.get('titulo', 'um livro')}.")
            if mongo_session is None:
                reservados.append((oid_livro, quantidade))
            preco_doc = livro["preco"]
            preco = preco_doc.to_decimal() if isinstance(preco_doc, Decimal128) else Decimal(str(preco_doc))
            if not preco.is_finite() or preco < 0:
                raise ValueError("Preço inválido para um livro do carrinho.")
            itens_pedido.append({
                "id_livro": oid_livro,
                "titulo": livro["titulo"],
                "quantidade": quantidade,
                "preco": preco,
            })
            total += preco * quantidade
        if not itens_pedido:
            raise ValueError("Seu carrinho está vazio.")
        pedido_id = Pedido(id_usuario, itens_pedido, datetime.now(timezone.utc), total).salvar(session=mongo_session)
        if pedido_id is None:
            raise RuntimeError("O pedido não foi confirmado pelo banco.")
        return pedido_id
    except Exception:
        rollback_failed = False
        if mongo_session is None:
            for oid_livro, quantidade in reversed(reservados):
                try:
                    livros_collection.update_one(
                        {"_id": oid_livro},
                        {"$inc": {"estoque": quantidade}},
                    )
                except Exception:
                    current_app.logger.error("Falha ao restaurar estoque após erro na compra.")
                    rollback_failed = True
        if rollback_failed:
            raise RuntimeError("Falha ao restaurar o estoque; solicite suporte.")
        raise


def _transacoes_indisponiveis(exc):
    if isinstance(exc, OperationFailure) and exc.code == 20:
        return True
    mensagem = str(exc).lower()
    return "transaction numbers are only allowed" in mensagem or "transactions are not supported" in mensagem


@app.context_processor
def formatadores():
    def preco(valor):
        return f"{decimal_para_decimal(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return {"formatar_preco": preco}


# Rota principal
@app.route("/")
def index():
    busca_form = BuscaForm()
    todos_livros = Livro.buscar_todos()
    livros_destaque = todos_livros[:4]  # Exemplo: 4 livros em destaque
    return render_template("index.html", livros=livros_destaque, form=busca_form)


# Rota de busca
@app.route("/buscar")
def buscar():
    try:
        pagina = max(int(request.args.get("pagina", 1)), 1)
    except (TypeError, ValueError):
        pagina = 1
    nome = request.args.get("nome", "")
    preco_min_raw = request.args.get("preco_min", "")
    preco_max_raw = request.args.get("preco_max", "")
    preco_min = parse_preco(preco_min_raw)
    preco_max = parse_preco(preco_max_raw)
    categorias = [value for value in request.args.getlist("categorias") if value]
    categoria_tipo = request.args.get("categoria_tipo", "incluir")
    tags_include = request.args.getlist("tags_include")
    tags_exclude = request.args.getlist("tags_exclude")
    mais_recente = request.args.get("mais_recente")
    num_autores = request.args.get("num_autores")

    form = BuscaForm()
    por_pagina = 12

    # Monta os filtros para a busca
    filtros = {}
    if nome:
        filtros["titulo"] = {"$regex": re.escape(nome), "$options": "i"}
    if preco_min is not None:
        try:
            filtros["preco"] = {"$gte": Decimal128(preco_min)}
        except (InvalidOperation, ValueError):
            filtros["_id"] = {"$exists": False}
    if preco_max is not None:
        try:
            filtros.setdefault("preco", {})["$lte"] = Decimal128(preco_max)
        except (InvalidOperation, ValueError):
            filtros["_id"] = {"$exists": False}
    if (preco_min_raw and preco_min is None) or (preco_max_raw and preco_max is None):
        filtros["_id"] = {"$exists": False}
        flash("Informe valores de preço válidos e não negativos.", "warning")
    if preco_min is not None and preco_max is not None and preco_min > preco_max:
        filtros["_id"] = {"$exists": False}
        flash("O preço mínimo não pode ser maior que o preço máximo.", "warning")
    if categorias:
        filtros["categoria"] = {"$nin" if categoria_tipo == "excluir" else "$in": categorias}
    if tags_include:
        filtros["tags"] = {"$all": tags_include}
    if tags_exclude:
        filtros.setdefault("tags", {})["$nin"] = tags_exclude
    if mais_recente in ("on", "1", "true"):
        filtros["mais_recente_edicao"] = True
    if num_autores:
        if num_autores in ("1", "2"):
            quantidade = int(num_autores)
            filtros["$or"] = [
                {"numero_autores": quantidade},
                {"numero_autores": {"$exists": False}, "autores": {"$size": quantidade}},
            ]
        elif num_autores == "3":
            filtros["$or"] = [
                {"numero_autores": {"$gte": 3}},
                {"numero_autores": {"$exists": False}, "autores.2": {"$exists": True}},
            ]

    livros, total = Livro.buscar_livros(filtros, pagina, por_pagina)
    total_paginas = (total // por_pagina) + (1 if total % por_pagina > 0 else 0)

    categorias = Livro.categorias_disponiveis()
    tags = Livro.tags_disponiveis()
    form.categorias.choices = [(value, value) for value in categorias]
    form.tags_include.choices = [(value, value) for value in tags]
    form.tags_exclude.choices = [(value, value) for value in tags]
    query_args = request.args.to_dict(flat=False)
    query_args.pop("pagina", None)

    return render_template(
        "catalogo.html",
        livros=livros,
        form=form,
        pagina=pagina,
        total_paginas=total_paginas,
        categorias=categorias,
        tags=tags,
        categoria_tipo=categoria_tipo,
        tags_include=tags_include,
        tags_exclude=tags_exclude,
        num_autores=num_autores,
        query_args=query_args,
    )


# Página do livro
@app.route("/livro/<id_livro>")
def livro(id_livro):
    livro = Livro.buscar_por_id(id_livro)
    if not livro:
        flash("Livro não encontrado!", "error")
        return redirect(url_for("index"))
    return render_template("livro.html", livro=livro)


@app.route("/carrinho/adicionar/<id_livro>", methods=["POST"])
def adicionar_carrinho(id_livro):
    livro = Livro.buscar_por_id(id_livro)
    if not livro:
        flash("Livro não encontrado!", "error")
        return redirect(url_for("index"))
    try:
        quantidade = max(int(request.form.get("quantidade", 1)), 1)
    except (TypeError, ValueError):
        quantidade = 1
    estoque = int(livro.get("estoque", 0) or 0)
    if estoque < 1:
        flash("Este livro está sem estoque.", "warning")
        return redirect(url_for("livro", id_livro=id_livro))
    carrinho = session.get("cart", {})
    if not isinstance(carrinho, dict):
        carrinho = {}
    quantidade_atual = max(int(carrinho.get(id_livro, 0) or 0), 0)
    carrinho[id_livro] = min(quantidade_atual + quantidade, estoque)
    session["cart"] = carrinho
    flash("Livro adicionado ao carrinho!", "success")
    return redirect(url_for("ver_carrinho"))


@app.route("/carrinho")
def ver_carrinho():
    itens = []
    total = Decimal("0")
    carrinho = session.get("cart", {})
    if not isinstance(carrinho, dict):
        carrinho = {}
    for id_livro, quantidade_raw in carrinho.items():
        try:
            quantidade = int(quantidade_raw)
        except (TypeError, ValueError):
            continue
        if quantidade <= 0:
            continue
        livro = Livro.buscar_por_id(id_livro)
        if not livro:
            continue
        preco = decimal_para_decimal(livro.get("preco"))
        subtotal = preco * int(quantidade)
        total += subtotal
        itens.append({"livro": livro, "quantidade": int(quantidade), "subtotal": subtotal})
    return render_template("carrinho.html", itens=itens, total=total)


@app.route("/carrinho/remover/<id_livro>", methods=["POST"])
def remover_carrinho(id_livro):
    carrinho = session.get("cart", {})
    carrinho.pop(id_livro, None)
    session["cart"] = carrinho
    flash("Livro removido do carrinho.", "info")
    return redirect(url_for("ver_carrinho"))


@app.route("/carrinho/finalizar", methods=["POST"])
def finalizar_pedido():
    if "user_id" not in session:
        flash("Faça login para finalizar o pedido.", "warning")
        return redirect(url_for("login"))
    carrinho = session.get("cart", {})
    if not isinstance(carrinho, dict) or not carrinho:
        flash("Seu carrinho está vazio.", "warning")
        return redirect(url_for("ver_carrinho"))
    if not Usuario.buscar_por_id(session["user_id"]):
        session.pop("user_id", None)
        flash("Sua sessão expirou. Faça login novamente.", "warning")
        return redirect(url_for("login"))
    try:
        if mongo_client is not None:
            try:
                with mongo_client.start_session() as mongo_session:
                    mongo_session.with_transaction(
                        lambda active_session: _processar_compra(
                            carrinho, session["user_id"], active_session
                        )
                    )
            except Exception as exc:
                if not _transacoes_indisponiveis(exc):
                    raise
                current_app.logger.warning(
                    "MongoDB sem suporte a transacoes nesta topologia; usando reserva condicional de estoque."
                )
                _processar_compra(carrinho, session["user_id"])
        else:
            _processar_compra(carrinho, session["user_id"])
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("ver_carrinho"))
    except Exception:
        current_app.logger.error("Falha ao finalizar pedido; verifique os logs do MongoDB e o estado do estoque.")
        flash(
            "Não foi possível confirmar a finalização. Confira seus pedidos antes de tentar novamente.",
            "error",
        )
        return redirect(url_for("ver_carrinho"))
    session["cart"] = {}
    flash("Pedido realizado com sucesso!", "success")
    return redirect(url_for("minha_conta"))


# Páginas institucionais
@app.route("/sobre")
def sobre():
    return render_template("about.html")


@app.route("/contato", methods=["GET", "POST"])
def contato():
    form = ContatoForm()
    if request.method == "POST" and form.validate_on_submit():
        if db is None:
            flash("Não foi possível enviar a mensagem porque o banco não está configurado.", "error")
            return render_template("contato.html", form=form)
        try:
            db.mensagens.insert_one({
                "nome": form.nome.data.strip(),
                "email": form.email.data.strip().lower(),
                "mensagem": form.mensagem.data.strip(),
                "data": datetime.now(),
            })
        except Exception:
            current_app.logger.error("Falha ao armazenar mensagem de contato.")
            flash("Não foi possível enviar sua mensagem. Tente novamente mais tarde.", "error")
            return render_template("contato.html", form=form)
        flash("Mensagem enviada com sucesso!", "success")
        return redirect(url_for("contato"))
    return render_template("contato.html", form=form)


@app.route("/faq")
def faq():
    return render_template("faq.html")


# Autenticação
@app.route("/login", methods=["GET", "POST"])
def login():
    form = LoginForm()
    if request.method == "POST" and form.validate_on_submit():
        usuario = Usuario.buscar_por_email(form.email.data)
        if usuario:
            senha_hash = usuario.get("senha")
            senha_hash_bytes = (
                senha_hash.encode("utf-8") if isinstance(senha_hash, str)
                else senha_hash if isinstance(senha_hash, bytes)
                else None
            )
            try:
                senha_valida = senha_hash_bytes and bcrypt.checkpw(
                    form.senha.data.encode("utf-8"),
                    senha_hash_bytes,
                )
            except (TypeError, ValueError):
                senha_valida = False
            if senha_valida:
                cart = session.get("cart", {})
                session.clear()
                if cart:
                    session["cart"] = cart
                session["user_id"] = str(usuario["_id"])
                if form.lembrar.data:
                    session.permanent = True
                flash("Login realizado com sucesso!", "success")
                return redirect(url_for("index"))
        flash("E-mail ou senha inválidos!", "error")
    return render_template("login.html", form=form)


@app.route("/cadastro", methods=["GET", "POST"])
def cadastro():
    form = CadastroForm()
    if request.method == "POST" and form.validate_on_submit():
        if form.senha.data != form.confirmar_senha.data:
            flash("As senhas não coincidem!", "error")
        else:
            usuario = Usuario(
                nome=form.nome.data, email=form.email.data, senha=form.senha.data
            )
            if usuario.salvar() is None:
                flash("Já existe uma conta cadastrada com este e-mail.", "error")
                return render_template("register.html", form=form)
            flash("Cadastro realizado com sucesso!", "success")
            return redirect(url_for("login"))
    return render_template("register.html", form=form)


@app.route("/logout", methods=["POST"])
def logout():
    session.pop("user_id", None)
    flash("Você saiu da sua conta.", "info")
    return redirect(url_for("index"))


# Área do cliente
@app.route("/minha-conta")
def minha_conta():
    if "user_id" not in session:
        flash("Faça login para acessar sua conta.", "warning")
        return redirect(url_for("login"))
    usuario = Usuario.buscar_por_id(session["user_id"])
    if not usuario:
        session.pop("user_id", None)
        flash("Sua sessão expirou. Faça login novamente.", "warning")
        return redirect(url_for("login"))
    pedidos = Pedido.buscar_por_usuario(session["user_id"])
    return render_template("conta.html", usuario=usuario, pedidos=pedidos)


@app.route("/recuperar-senha", methods=["GET", "POST"])
def recuperar_senha():
    form = RecoveryPasswordForm()
    if form.validate_on_submit():
        if not email_smtp_configurado():
            flash("A recuperação está indisponível: configure o SMTP no arquivo .env.", "error")
            return render_template("recovery_password.html", form=form)
        if db is None:
            flash("A recuperação está indisponível porque o banco de dados não está configurado.", "error")
            return render_template("recovery_password.html", form=form)
        usuario = Usuario.buscar_por_email(form.email.data)
        if usuario:
            token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            tokens = db.reset_tokens
            tokens.create_index("expires_at", expireAfterSeconds=0)
            tokens.create_index("token_hash", unique=True)
            tokens.insert_one({
                "user_id": usuario["_id"],
                "token_hash": token_hash,
                "expires_at": datetime.now(timezone.utc) + timedelta(minutes=30),
            })
            link = os.environ["APP_BASE_URL"].rstrip("/") + url_for("redefinir_senha", token=token)
            try:
                enviar_email_recuperacao(form.email.data, link)
            except Exception:
                tokens.delete_one({"token_hash": token_hash})
                current_app.logger.error("Falha ao enviar mensagem de recuperacao de senha.")
                flash("Não foi possível enviar o e-mail de recuperação. Tente novamente mais tarde.", "error")
                return render_template("recovery_password.html", form=form)
        flash(
            "Se o e-mail estiver cadastrado, você receberá um link para redefinir sua senha.",
            "success",
        )
        return redirect(url_for("login"))
    return render_template("recovery_password.html", form=form)


@app.route("/redefinir-senha/<token>", methods=["GET", "POST"])
def redefinir_senha(token):
    form = RedefinirSenhaForm()
    if db is None:
        flash("A redefinição está indisponível porque o banco de dados não está configurado.", "error")
        return redirect(url_for("recuperar_senha"))
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    token_doc = db.reset_tokens.find_one({
        "token_hash": token_hash,
        "expires_at": {"$gt": datetime.now(timezone.utc)},
    })
    if not token_doc:
        flash("Este link de redefinição é inválido ou expirou.", "error")
        return redirect(url_for("recuperar_senha"))
    if form.validate_on_submit():
        if form.senha.data != form.confirmar_senha.data:
            flash("As senhas não coincidem.", "error")
            return render_template("reset_password.html", form=form)
        consumido = db.reset_tokens.delete_one({
            "_id": token_doc["_id"],
            "expires_at": {"$gt": datetime.now(timezone.utc)},
        })
        if consumido.deleted_count != 1:
            flash("Este link de redefinição já foi usado ou expirou.", "error")
            return redirect(url_for("recuperar_senha"))
        db.reset_tokens.delete_many({"user_id": token_doc["user_id"]})
        if not Usuario.atualizar_senha(token_doc["user_id"], form.senha.data):
            flash("Não foi possível atualizar a senha. Solicite um novo link.", "error")
            return render_template("reset_password.html", form=form)
        flash("Senha redefinida com sucesso. Faça login.", "success")
        return redirect(url_for("login"))
    return render_template("reset_password.html", form=form)


if __name__ == "__main__":
    debug_enabled = os.getenv("FLASK_DEBUG", "").lower() in ("1", "true", "yes")
    is_production = os.getenv("FLASK_ENV", "").lower() == "production"
    app.run(debug=debug_enabled and not is_production)
