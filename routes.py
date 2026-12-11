from datetime import datetime
from decimal import Decimal

import bcrypt
from bson import Decimal128
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, flash, session
from forms import LoginForm, CadastroForm, ContatoForm, BuscaForm, RecoveryPasswordForm
from models import Livro, Usuario, Pedido, db
import os

load_dotenv()
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or "chave-local-temporaria-troque-no-.env"


def decimal_para_float(value):
    if isinstance(value, Decimal128):
        return float(value.to_decimal())
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


@app.context_processor
def formatadores():
    def preco(valor):
        return f"{decimal_para_float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return {"formatar_preco": preco}


# Rota principal
@app.route("/")
def index():
    busca_form = BuscaForm()
    todos_livros = Livro.buscar_todos() or []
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
    preco_min = request.args.get("preco_min", None)
    preco_max = request.args.get("preco_max", None)
    categorias = request.args.getlist("categorias")
    tags_include = request.args.getlist("tags_include")
    tags_exclude = request.args.getlist("tags_exclude")
    mais_recente = request.args.get("mais_recente")
    num_autores = request.args.get("num_autores")

    form = BuscaForm()
    por_pagina = 12

    # Monta os filtros para a busca
    filtros = {}
    if nome:
        filtros["titulo"] = {"$regex": nome, "$options": "i"}
    if preco_min:
        filtros["preco"] = {"$gte": Decimal128(Decimal(preco_min))}
    if preco_max:
        filtros.setdefault("preco", {})["$lte"] = Decimal128(Decimal(preco_max))
    if categorias:
        filtros["categoria"] = {"$in": categorias}
    if tags_include:
        filtros["tags"] = {"$all": tags_include}
    if tags_exclude:
        filtros["tags"] = {"$nin": tags_exclude}
    if tags_include and tags_exclude:
        filtros["tags"] = {"$all": tags_include, "$nin": tags_exclude}
    if mais_recente:
        filtros["mais_recente_edicao"] = True
    if num_autores:
        if num_autores == "3":
            filtros["numero_autores"] = {"$gte": 3}
        else:
            filtros["numero_autores"] = int(num_autores)

    # Busca paginada via modelo (com fallback caso o método retorne None)
    res = Livro.buscar_livros(filtros, pagina, por_pagina)
    if isinstance(res, tuple) and len(res) == 2:
        livros, total = res
        livros = livros or []
        total = int(total or 0)
    else:
        livros = res or []
        total = len(livros)
    total_paginas = (total // por_pagina) + (1 if total % por_pagina > 0 else 0)

    # Preenche o form com os valores dos filtros (para manter estado)
    if request.method == "POST":
        form.process(request.form)

    categorias = Livro.categorias_disponiveis() or []
    tags = Livro.tags_disponiveis() or []

    return render_template(
        "catalogo.html",
        livros=livros,
        form=form,
        pagina=pagina,
        total_paginas=total_paginas,
        categorias=categorias,
        tags=tags,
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
    carrinho = session.setdefault("cart", {})
    carrinho[id_livro] = min(int(carrinho.get(id_livro, 0)) + quantidade, int(livro.get("estoque", 0) or 0))
    if carrinho[id_livro] <= 0:
        carrinho.pop(id_livro, None)
    session["cart"] = carrinho
    flash("Livro adicionado ao carrinho!", "success")
    return redirect(url_for("ver_carrinho"))


@app.route("/carrinho")
def ver_carrinho():
    itens = []
    total = Decimal("0")
    for id_livro, quantidade in session.get("cart", {}).items():
        livro = Livro.buscar_por_id(id_livro)
        if not livro:
            continue
        preco = decimal_para_float(livro.get("preco"))
        subtotal = Decimal(str(preco)) * int(quantidade)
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
    if not carrinho:
        flash("Seu carrinho está vazio.", "warning")
        return redirect(url_for("ver_carrinho"))
    itens_pedido = []
    total = Decimal("0")
    for id_livro, quantidade in carrinho.items():
        livro = Livro.buscar_por_id(id_livro)
        if not livro:
            continue
        preco = Decimal(str(decimal_para_float(livro.get("preco"))))
        quantidade = int(quantidade)
        itens_pedido.append({
            "id_livro": id_livro,
            "titulo": livro["titulo"],
            "quantidade": quantidade,
            "preco": preco,
        })
        total += preco * quantidade
    if not itens_pedido:
        flash("Não foi possível finalizar o pedido.", "error")
        return redirect(url_for("ver_carrinho"))
    pedido = Pedido(session["user_id"], itens_pedido, datetime.now(), total)
    pedido.salvar()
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
        if db is not None:
            db.mensagens.insert_one({
                "nome": form.nome.data.strip(),
                "email": form.email.data.strip().lower(),
                "mensagem": form.mensagem.data.strip(),
                "data": datetime.now(),
            })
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
            try:
                senha_valida = senha_hash and bcrypt.checkpw(
                    form.senha.data.encode("utf-8"),
                    senha_hash.encode("utf-8") if isinstance(senha_hash, str) else senha_hash,
                )
            except (TypeError, ValueError):
                senha_valida = False
            if senha_valida:
                session["user_id"] = str(usuario["_id"])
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


@app.route("/logout")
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
    pedidos = Pedido.buscar_por_usuario(session["user_id"]) or []
    return render_template("conta.html", usuario=usuario, pedidos=pedidos)


@app.route("/recuperar-senha", methods=["GET", "POST"])
def recuperar_senha():
    form = RecoveryPasswordForm()
    if form.validate_on_submit():
        # Aqui você processa o e-mail, gera o link, envia e-mail, etc.
        flash(
            "Se o e-mail estiver cadastrado, você receberá um link para redefinir sua senha.",
            "success",
        )
        return redirect(url_for("login"))
    return render_template("recovery_password.html", form=form)


if __name__ == "__main__":
    app.run(debug=True)
