"""Fill the sandbox: users, a shop with images and files, every field type, and a few
trash items already made (from objects kept apart for that, named "Trashed ...").

    python manage.py seed            # after migrate, on an empty database
    python manage.py seed --bulk 2000  # also a brand with 2000 products, for large items

Local use only: the users' passwords are SANDBOX_PASSWORD, "sandbox" if unset.
"""

import datetime as dt
import decimal
import io
import os
import random
import uuid

from django.contrib.auth.models import Group, Permission, User
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

import trashcan
from shop import models as m

COLOURS = ["#c0392b", "#27ae60", "#2980b9", "#8e44ad", "#d35400", "#16a085", "#2c3e50"]


def image(text, size=(480, 320), fmt="PNG", colour=None):
    """A ContentFile holding a picture with `text` on it."""
    from PIL import Image, ImageDraw

    picture = Image.new("RGB", size, colour or random.choice(COLOURS))
    ImageDraw.Draw(picture).text((20, size[1] // 2 - 10), text, fill="white", font_size=28)
    buffer = io.BytesIO()
    picture.save(buffer, fmt)
    return ContentFile(buffer.getvalue(), name=f"{slug(text)}.{fmt.lower()}")


def document(name, text):
    return ContentFile(text.encode(), name=name)


def slug(text):
    return "".join(c if c.isalnum() else "-" for c in text.lower()).strip("-")


class Command(BaseCommand):
    help = "Fill the sandbox with users, shop data, files and a few trash items."

    def add_arguments(self, parser):
        parser.add_argument("--bulk", type=int, default=0, help="products in a bulk brand")

    def handle(self, *args, bulk, **options):
        if m.Brand.objects.exists():
            raise CommandError("The database has data already: run sandbox/reset.sh.")
        random.seed(7)
        self.password = os.environ.get("SANDBOX_PASSWORD", "sandbox")
        users = self.users()
        shop = self.shop(users)
        self.zoo()
        self.archive()
        self.folders()
        if bulk:
            self.bulk(bulk)
        self.trash(users, shop)
        self.stdout.write(self.style.SUCCESS("Seeded. Sign in at http://127.0.0.1:8000/admin/"))
        for user in users.values():
            self.stdout.write(f"  {user.username:<8} {self.password}")

    # --- users -----------------------------------------------------------------------

    def users(self):
        admin = User.objects.create_superuser("admin", "admin@example.com", self.password)

        # Sees and restores the trash, but may only delete products, images and reviews:
        # trash items of brands, orders... stay out of its list.
        clerks = Group.objects.create(name="Clerks")
        codenames = ["view_trashitem", "restore_trashitem"]
        for model in ("product", "productimage", "review", "productdetail", "supply"):
            codenames += [f"{action}_{model}" for action in ("view", "change", "delete")]
        clerks.permissions.set(Permission.objects.filter(codename__in=codenames))
        clerk = User.objects.create_user("clerk", "clerk@example.com", self.password)
        clerk.is_staff = True
        clerk.save()
        clerk.groups.add(clerks)

        # Staff without trash permissions: no Trash items page at all.
        staff = User.objects.create_user("staff", "staff@example.com", self.password)
        staff.is_staff = True
        staff.save()
        staff.user_permissions.set(
            Permission.objects.filter(codename__startswith="view_").exclude(
                content_type__app_label="trashcan"
            )
        )

        buyer = User.objects.create_user(
            "buyer", "buyer@example.com", self.password, first_name="Noura", last_name="Q8"
        )
        return {"admin": admin, "clerk": clerk, "staff": staff, "buyer": buyer}

    # --- the shop --------------------------------------------------------------------

    def shop(self, users):
        root = m.Category.objects.create(name="Electronics")
        phones = m.Category.objects.create(name="Phones", parent=root)
        laptops = m.Category.objects.create(name="Laptops", parent=root)
        m.Category.objects.create(name="Android", parent=phones)
        m.Category.objects.create(name="Uncategorised")
        for name, category in [("Summer sale", phones), ("Back to school", laptops)]:
            m.Banner.objects.create(title=name, category=category, image=image(name, (900, 200)))

        tags = [m.Tag.objects.create(name=n) for n in ("new", "sale", "best-seller", "عربي")]
        main = m.Warehouse.objects.create(name="Shuwaikh", city="Kuwait City")
        spare = m.Warehouse.objects.create(name="Empty warehouse", city="Ahmadi")
        suppliers = [
            m.Supplier.objects.create(code="SUP-001", name="Gulf Supplies"),
            m.Supplier.objects.create(code="SUP-002", name="Desert Trading"),
        ]

        brands = []
        for name in ("Acme", "Globex"):
            brand = m.Brand.objects.create(
                name=name,
                slug=slug(name),
                logo=image(name, (200, 200)),
                website=f"https://{slug(name)}.example.com",
            )
            m.Attachment.objects.create(
                target=brand,
                file=document(f"{slug(name)}-contract.txt", f"Contract with {name}"),
                note=f"{name} contract",
            )
            brands.append(brand)

        products = []
        for i, (brand, category) in enumerate(
            [(b, c) for b in brands for c in (phones, laptops, None)], start=1
        ):
            products.append(
                self.product(
                    f"{brand.name} item {i}", brand, category, main, users, tags, suppliers
                )
            )
        digital = m.DigitalProduct.objects.create(
            brand=brands[0],
            category=laptops,
            name="Acme Office (licence)",
            slug="acme-office",
            sku="ACME-OFFICE",
            price=decimal.Decimal("49.990"),
            download=document("acme-office.zip", "not really a zip"),
            licence_key="AAAA-BBBB-CCCC-DDDD",
        )
        products.append(digital)

        buyer = users["buyer"]
        customer = m.Customer.objects.create(
            user=buyer, phone="+965 5000 0000", national_id="290010100001", avatar=image("NQ")
        )
        order = m.Order.objects.create(customer=customer, status=m.Order.Status.PAID)
        for product in products[:2]:
            m.OrderLine.objects.create(
                order=order, product=product, quantity=2, unit_price=product.price
            )
        for product in products[2:5]:
            m.Wishlist.objects.create(user=buyer, product=product)
        return {
            "brands": brands,
            "products": products,
            "spare": spare,
            "phones": phones,
            "tags": tags,
            "suppliers": suppliers,
            "main": main,
        }

    def product(self, name, brand, category, warehouse, users, tags, suppliers):
        product = m.Product.objects.create(
            brand=brand,
            category=category,
            warehouse=warehouse,
            created_by=users["admin"],
            name=name,
            slug=slug(name),
            sku=slug(name).upper(),
            price=decimal.Decimal(random.randint(1000, 999999)) / 1000,
        )
        product.tags.set(random.sample(tags, 2))
        m.ProductDetail.objects.create(
            product=product,
            description=f"All about {name}.\nSecond line, and some Arabic: منتج ممتاز",
            weight_kg=random.uniform(0.1, 3),
            specs={"colour": "black", "ports": ["usb-c", "hdmi"], "battery": {"mah": 5000}},
        )
        for position in range(2):
            m.ProductImage.objects.create(
                product=product,
                image=image(f"{name} #{position + 1}"),
                alt=f"{name} picture {position + 1}",
                position=position,
            )
        for supplier in suppliers:
            m.Supply.objects.create(
                product=product, supplier=supplier, cost=product.price * decimal.Decimal("0.6")
            )
        m.Review.objects.create(
            product=product, author=users["buyer"], rating=random.randint(1, 5), body="Fine."
        )
        m.SlugLink.objects.create(product=product, url=f"https://example.com/p/{product.slug}")
        m.PageView.objects.create(product=product)
        m.Attachment.objects.create(
            target=product, file=document(f"{product.slug}-manual.txt", "Manual"), note="Manual"
        )
        return product

    # --- every field type ------------------------------------------------------------

    def zoo(self):
        m.FieldZoo.objects.create(
            label="Everything set",
            big_int=-(2**63),
            small_int=-32768,
            integer=2**31 - 1,
            positive_big=2**63 - 1,
            positive=2**31 - 1,
            positive_small=32767,
            floating=3.141592653589793,
            decimal=decimal.Decimal("1234567890.0123456789"),
            flag=True,
            colour=m.FieldZoo.Colour.GREEN,
            text='Multi-line\ntext with emoji 🗑️, Arabic «سلة المحذوفات» and "quotes"',
            slug="every-thing",
            email="zoo@example.com",
            url="https://example.com/path?query=1#frag",
            ipv4="192.168.1.10",
            ipv6="2001:db8::1",
            uuid=uuid.uuid4(),
            date=dt.date(1999, 12, 31),
            time=dt.time(23, 59, 59, 999999),
            datetime=timezone.now(),
            duration=dt.timedelta(days=3, hours=4, microseconds=5),
            binary=bytes(range(256)),
            json={"list": [1, 2.5, None, True], "nested": {"ar": "نص"}, "empty": {}},
            file=document("zoo.txt", "a file"),
            image=image("Zoo", fmt="JPEG"),
        )
        m.FieldZoo.objects.create(label="Everything empty")
        m.FieldZoo.objects.create(
            label="Edge values",
            integer=0,
            floating=-0.0,
            decimal=decimal.Decimal("-0.0000000001"),
            flag=False,
            json=[],  # a JSON list, not an object
            binary=b"",
            duration=dt.timedelta(0),
            datetime=dt.datetime(1970, 1, 1, tzinfo=dt.UTC),
        )

    def archive(self):
        for title in ("Old catalogue", "2024 price list"):
            entry = m.ArchiveEntry.objects.create(title=title)
            m.ArchiveNote.objects.create(entry=entry, body=f"Notes on {title}")

    def folders(self):
        if not hasattr(m, "Folder"):
            return
        folder = m.Folder.objects.create(name="Invoices")
        m.DbFile.objects.create(folder=folder, name="invoice-1.pdf")
        m.DbFile.objects.create(folder=folder, name="invoice-2.pdf")
        m.DbShortcut.objects.create(folder=folder, name="Shortcut to Invoices")

    def bulk(self, count):
        brand = m.Brand.objects.create(name="Bulk brand", slug="bulk-brand")
        m.Product.objects.bulk_create(
            m.Product(brand=brand, name=f"Bulk {i}", slug=f"bulk-{i}", sku=f"BULK-{i}", price=1)
            for i in range(count)
        )
        self.stdout.write(f"Bulk brand: {count} products. Delete it to see a large item.")

    # --- trash items made in advance -------------------------------------------------

    def trash(self, users, shop):
        tags, suppliers, main = shop["tags"], shop["suppliers"], shop["main"]

        # A brand with everything under it: one item, many rows, files kept.
        brand = m.Brand.objects.create(
            name="Trashed brand", slug="trashed-brand", logo=image("Trashed brand")
        )
        for i in range(2):
            self.product(
                f"Trashed product {i}", brand, shop["phones"], main, users, tags, suppliers
            )
        with trashcan.actor(users["admin"]):
            brand.delete()

        # A product, deleted by the clerk; its wishlist row is unlinked, not deleted.
        product = self.product(
            "Trashed phone", shop["brands"][0], shop["phones"], main, users, tags, suppliers
        )
        m.Wishlist.objects.create(user=users["buyer"], product=product)
        with trashcan.actor(users["clerk"]):
            product.delete()

        # A slug now taken by a new product: restoring the old one reports the conflict.
        old = self.product("Reused slug", shop["brands"][1], None, main, users, tags, suppliers)
        old.delete()
        m.Product.objects.create(
            brand=shop["brands"][1],
            name="Reused slug (new)",
            slug="reused-slug",
            sku="REUSED-NEW",
            price=1,
        )

        # A category with a banner: the banner moves to "Uncategorised" (SET_DEFAULT).
        category = m.Category.objects.create(name="Trashed category")
        m.Banner.objects.create(title="Trashed category banner", category=category)
        category.delete()

        # A queryset delete: one item per row.
        m.FieldZoo.objects.create(label="Trashed zoo row A", integer=1)
        m.FieldZoo.objects.create(label="Trashed zoo row B", json={"b": 2})
        m.FieldZoo.objects.filter(label__startswith="Trashed").delete()

        # A user: password never stored (EXCLUDE_FIELDS); customer cascades with it.
        leaver = User.objects.create_user("leaver", "leaver@example.com", self.password)
        m.Customer.objects.create(user=leaver, national_id="123456789012")
        leaver.delete()

        # Expired already: `manage.py trashcan_empty` deletes it for good.
        expired = self.product(
            "Expired product", shop["brands"][0], None, main, users, tags, suppliers
        )
        expired.delete()
        from trashcan.models import TrashItem

        TrashItem.objects.filter(label="Expired product").update(
            deleted_at=timezone.now() - dt.timedelta(days=90)
        )

        # In the archive database.
        m.ArchiveEntry.objects.create(title="Trashed archive entry").delete()

        # Django 6.1 database-level cascade.
        if hasattr(m, "Folder"):
            folder = m.Folder.objects.create(name="Trashed folder")
            m.DbFile.objects.create(folder=folder, name="gone.pdf")
            m.DbShortcut.objects.create(folder=folder, name="Shortcut to gone")
            folder.delete()

        self.stdout.write(
            f"Trash: {TrashItem.objects.count()} items here, "
            f"{TrashItem.objects.using('archive').count()} in the archive database "
            f"({connection.vendor})."
        )
