# Sandbox

A small shop, built to try django-trashcan by hand. It uses the code in `src/`, so
anything you change there shows up straight away. It is for local use only: `DEBUG` is
on, and the secret key and passwords are fixed.

```bash
sandbox/reset.sh               # start from nothing: databases, media, migrations, data
sandbox/manage.sh runserver    # http://127.0.0.1:8000/admin/
```

Users (the password is `sandbox`, or `SANDBOX_PASSWORD` when you run `reset.sh`):

| User    | Can do                                                                       |
|---------|------------------------------------------------------------------------------|
| `admin` | everything                                                                   |
| `clerk` | view and restore trash items, but only sees products, images, reviews, details and supplies |
| `staff` | view the shop; no Trash items page                                           |
| `buyer` | not staff; has a customer, an order and a wishlist                           |

Other ways to run it:

```bash
DB=postgres sandbox/reset.sh   # PostgreSQL 17 in Docker, port 5440 (sandbox/compose.yml)
DB=mysql sandbox/reset.sh      # MySQL 8.4 in Docker, port 3320 (mysqlclient needs libmysqlclient-dev)
sandbox/reset.sh --bulk 2000   # adds a brand with 2000 products: delete it for a large item
PURGE_FILES=1 sandbox/manage.sh runserver   # deleting for good also deletes the files
docker compose -f sandbox/compose.yml down -v   # remove the containers when you are done
```

Use the same `DB=` for `manage.sh` that you used for `reset.sh`.

## What is in it

`shop/models.py` lists every relation at the top. In short:

- **Every field type**: the Field zoo rows "Everything set", "Everything empty" and "Edge
  values". Their values include `BinaryField`, `JSONField` (an object and a list),
  durations, IPv6, 20-digit decimals, Arabic text and emoji, `db_default` and
  `GeneratedField`.
- **Primary keys**: UUID (Product), text (Supplier), and a one-to-one primary key
  (ProductDetail).
- **on_delete**: CASCADE, SET_NULL, SET_DEFAULT (Banner → "Uncategorised"), PROTECT
  (Warehouse), RESTRICT (OrderLine → Product), and on Django 6.1 DB_CASCADE and
  DB_SET_NULL (Folder).
- **Other relations**: a self-referencing FK (Category), many-to-many with an
  automatic table (tags) and with `through` (Supply), a generic FK (Attachment), a
  `to_field` FK (SlugLink → Product.slug), multi-table inheritance (DigitalProduct) and
  a proxy (FeaturedProduct).
- **Files**: logos, product images (with width and height fields), banners, avatars,
  attachments and downloads, all in `sandbox/media/`. django-cleanup is installed.
- **Settings** (`project/settings.py`):
  - `shop.*` and `auth.User` are listed.
  - Review keeps its items 7 days.
  - PageView is excluded.
  - `EXCLUDE_FIELDS` covers the user's password, `Customer.national_id` and
    `DigitalProduct.licence_key`.
- **Two databases**: ArchiveEntry and ArchiveNote live in `archive`. Switch to it with
  the *database* filter on Trash items.

## Ready-made trash items

The seed deletes a few objects, so the trash has something in it from the start:

| Item                    | What to try                                                      |
|-------------------------|------------------------------------------------------------------|
| Trashed brand           | 23 rows from a cascade; its images are still in `media/`; restore all of it |
| Trashed phone           | deleted by `clerk`; restoring it links the wishlist row again    |
| Reused slug             | a new product took its slug: the restore is refused and says why |
| Trashed category        | its banner moved to "Uncategorised"; a restore moves it back     |
| Trashed zoo row A and B | a queryset delete makes one item per row                         |
| leaver (user)           | its customer went with it; once restored, the password and national ID are empty |
| Expired product         | 90 days old: `sandbox/manage.sh trashcan_empty` deletes it for good |
| Trashed folder          | Django 6.1 database cascade; the shortcut is unlinked            |
| Trashed archive entry   | in the `archive` database                                        |

## More things to try

- Delete the "Shuwaikh" warehouse: PROTECT stops it, and nothing goes to the trash.
- Delete "Acme item 1" (it has an order line): RESTRICT stops it. Delete the order
  first, then the product.
- Delete a product, then its brand, then restore only the product. It needs its brand,
  so the restore is refused unless you choose "Restore with parents".
- Sign in as `clerk`: brand items don't appear in its list.
- Delete a PageView row on its own: it is excluded, so it is deleted for good. When a
  product's delete cascades to its PageView rows, the product's item does include them.
- Run raw SQL (`sandbox/manage.sh dbshell`) or `queryset.update()`: neither is caught.
- Look at the snapshot of "Trashed brand" in the admin (`sandbox/manage.sh shell`, then
  `TrashItem.objects.get(label="Trashed brand").snapshot`).
