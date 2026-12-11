import requests
import json

from flask import Flask, request, Response, render_template, redirect, current_app, g
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from flask_marshmallow import Marshmallow
from flask_migrate import Migrate

from importlib import import_module

from config import Config

from flask_mail import Mail

app = Flask(__name__)
app.config.from_object(Config)
cors = CORS(app)

CORS(app, supports_credentials=True)

db = SQLAlchemy(app) 
ma = Marshmallow(app)

migrate = Migrate(app, db)

mail = Mail(app)

# L'authentification passe par Keycloak : les jetons sont validés par
# `auth.py`, il n'y a plus de blueprint /auth de pypnusershub.
import routes
app.register_blueprint(routes.bp)

# Commande `flask synchro-radis` : SOCLE tire les réserves depuis l'API de
# RADIS au lieu d'être écrit directement par elle.
import synchro_radis
synchro_radis.enregistrer_commandes(app)
