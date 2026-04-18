import os
import uuid
from datetime import datetime
from functools import wraps

from flask import (
    Flask,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import or_
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename


BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "images")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}


app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-secret-key")
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(BASE_DIR, "real_estate.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["LISTINGS_PER_PAGE"] = 6

db = SQLAlchemy(app)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    properties = db.relationship("Property", backref="owner", lazy=True, cascade="all, delete-orphan")


class Property(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=False)
    price = db.Column(db.Float, nullable=False)
    location = db.Column(db.String(150), nullable=False)
    area = db.Column(db.String(100), nullable=False)
    image_filename = db.Column(db.String(255), nullable=True)
    contact = db.Column(db.String(120), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)


def ensure_upload_folder():
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def save_image(file_storage):
    if not file_storage or not file_storage.filename:
        return None

    if not allowed_file(file_storage.filename):
        return None

    ensure_upload_folder()
    original_name = secure_filename(file_storage.filename)
    extension = original_name.rsplit(".", 1)[1].lower()
    unique_name = f"{uuid.uuid4().hex}.{extension}"
    file_storage.save(os.path.join(app.config["UPLOAD_FOLDER"], unique_name))
    return unique_name


def delete_image(filename):
    if not filename:
        return

    image_path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
    if os.path.exists(image_path):
        os.remove(image_path)


def current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    return db.session.get(User, user_id)


def is_admin_user(user):
    if not user:
        return False
    admin_emails = {
        email.strip().lower()
        for email in os.environ.get("ADMIN_EMAILS", "admin@example.com").split(",")
        if email.strip()
    }
    return user.username.lower() == "admin" or user.email.lower() in admin_emails


def login_required(view_func):
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if not g.user:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)

    return wrapped_view


def admin_required(view_func):
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if not g.user or not is_admin_user(g.user):
            flash("Admin access is required for that page.", "danger")
            return redirect(url_for("index"))
        return view_func(*args, **kwargs)

    return wrapped_view


def validate_property_form(form, image_required=False):
    errors = []

    title = form.get("title", "").strip()
    description = form.get("description", "").strip()
    location = form.get("location", "").strip()
    area = form.get("area", "").strip()
    contact = form.get("contact", "").strip()
    price_raw = form.get("price", "").strip()

    if len(title) < 3:
        errors.append("Title must be at least 3 characters long.")
    if len(description) < 20:
        errors.append("Description must be at least 20 characters long.")
    if not location:
        errors.append("Location is required.")
    if not area:
        errors.append("Area is required.")
    if not contact:
        errors.append("Seller contact information is required.")

    try:
        price = float(price_raw)
        if price <= 0:
            errors.append("Price must be greater than zero.")
    except ValueError:
        price = None
        errors.append("Please enter a valid numeric price.")

    image = request.files.get("image")
    if image_required and (not image or not image.filename):
        errors.append("Please upload a property image.")
    elif image and image.filename and not allowed_file(image.filename):
        errors.append("Only PNG, JPG, JPEG, GIF, and WEBP images are allowed.")

    return errors, price


@app.before_request
def load_logged_in_user():
    g.user = current_user()
    g.is_admin = is_admin_user(g.user)


@app.context_processor
def inject_globals():
    return {"current_year": datetime.now().year}


@app.route("/")
def index():
    page = request.args.get("page", 1, type=int)
    location = request.args.get("location", "").strip()
    min_price = request.args.get("min_price", "").strip()
    max_price = request.args.get("max_price", "").strip()

    query = Property.query.order_by(Property.id.desc())

    if location:
        query = query.filter(or_(Property.location.ilike(f"%{location}%"), Property.title.ilike(f"%{location}%")))

    if min_price:
        try:
            query = query.filter(Property.price >= float(min_price))
        except ValueError:
            flash("Minimum price filter was ignored because it is not valid.", "warning")

    if max_price:
        try:
            query = query.filter(Property.price <= float(max_price))
        except ValueError:
            flash("Maximum price filter was ignored because it is not valid.", "warning")

    pagination = query.paginate(page=page, per_page=app.config["LISTINGS_PER_PAGE"], error_out=False)
    return render_template(
        "index.html",
        properties=pagination.items,
        pagination=pagination,
        filters={"location": location, "min_price": min_price, "max_price": max_price},
    )


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        errors = []
        if len(username) < 3:
            errors.append("Username must be at least 3 characters long.")
        if "@" not in email or "." not in email:
            errors.append("Please enter a valid email address.")
        if len(password) < 6:
            errors.append("Password must be at least 6 characters long.")
        if password != confirm_password:
            errors.append("Passwords do not match.")
        if User.query.filter_by(username=username).first():
            errors.append("That username is already taken.")
        if User.query.filter_by(email=email).first():
            errors.append("That email is already registered.")

        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("register.html")

        user = User(username=username, email=email, password=generate_password_hash(password))
        db.session.add(user)
        db.session.commit()

        flash("Registration successful. You can now log in.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = User.query.filter_by(email=email).first()
        if not user or not check_password_hash(user.password, password):
            flash("Invalid email or password.", "danger")
            return render_template("login.html")

        session.clear()
        session["user_id"] = user.id
        flash("Welcome back. You are now logged in.", "success")
        return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))


@app.route("/property/<int:property_id>")
def property_detail(property_id):
    property_item = Property.query.get_or_404(property_id)
    return render_template("property_detail.html", property_item=property_item)


@app.route("/add-property", methods=["GET", "POST"])
@login_required
def add_property():
    if request.method == "POST":
        errors, price = validate_property_form(request.form, image_required=True)

        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("add_property.html", form_mode="create", property_item=None)

        image_filename = save_image(request.files.get("image"))
        property_item = Property(
            title=request.form["title"].strip(),
            description=request.form["description"].strip(),
            price=price,
            location=request.form["location"].strip(),
            area=request.form["area"].strip(),
            image_filename=image_filename,
            contact=request.form["contact"].strip(),
            user_id=g.user.id,
        )
        db.session.add(property_item)
        db.session.commit()

        flash("Property listing created successfully.", "success")
        return redirect(url_for("dashboard"))

    return render_template("add_property.html", form_mode="create", property_item=None)


@app.route("/dashboard")
@login_required
def dashboard():
    properties = Property.query.filter_by(user_id=g.user.id).order_by(Property.id.desc()).all()
    return render_template("dashboard.html", properties=properties)


@app.route("/property/<int:property_id>/edit", methods=["GET", "POST"])
@login_required
def edit_property(property_id):
    property_item = Property.query.get_or_404(property_id)

    if property_item.user_id != g.user.id and not g.is_admin:
        flash("You can only edit your own listings.", "danger")
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        errors, price = validate_property_form(request.form, image_required=False)
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("add_property.html", form_mode="edit", property_item=property_item)

        image = request.files.get("image")
        if image and image.filename:
            new_filename = save_image(image)
            if new_filename:
                delete_image(property_item.image_filename)
                property_item.image_filename = new_filename

        property_item.title = request.form["title"].strip()
        property_item.description = request.form["description"].strip()
        property_item.price = price
        property_item.location = request.form["location"].strip()
        property_item.area = request.form["area"].strip()
        property_item.contact = request.form["contact"].strip()

        db.session.commit()
        flash("Property updated successfully.", "success")
        return redirect(url_for("dashboard"))

    return render_template("add_property.html", form_mode="edit", property_item=property_item)


@app.post("/property/<int:property_id>/delete")
@login_required
def delete_property(property_id):
    property_item = Property.query.get_or_404(property_id)

    if property_item.user_id != g.user.id and not g.is_admin:
        flash("You can only delete your own listings.", "danger")
        return redirect(url_for("dashboard"))

    owner_id = property_item.user_id
    delete_image(property_item.image_filename)
    db.session.delete(property_item)
    db.session.commit()
    flash("Property deleted successfully.", "info")

    if g.is_admin and owner_id != g.user.id:
        return redirect(url_for("admin_panel"))
    return redirect(url_for("dashboard"))


@app.route("/admin")
@admin_required
def admin_panel():
    users = User.query.order_by(User.username.asc()).all()
    properties = Property.query.order_by(Property.id.desc()).all()
    return render_template("admin.html", users=users, properties=properties)


@app.post("/admin/property/<int:property_id>/delete")
@admin_required
def admin_delete_property(property_id):
    property_item = Property.query.get_or_404(property_id)
    delete_image(property_item.image_filename)
    db.session.delete(property_item)
    db.session.commit()
    flash("Listing removed by admin.", "warning")
    return redirect(url_for("admin_panel"))


@app.cli.command("init-db")
def init_db_command():
    ensure_upload_folder()
    db.create_all()
    print("Database initialized successfully.")


def create_app():
    ensure_upload_folder()
    with app.app_context():
        db.create_all()
    return app


create_app()


if __name__ == "__main__":
    app.run(debug=True)
