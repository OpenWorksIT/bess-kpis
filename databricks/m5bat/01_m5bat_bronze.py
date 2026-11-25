# Databricks notebook source
# MAGIC %md
# MAGIC # M5BAT field tests: raw files into bronze
# MAGIC
# MAGIC Loads the public M5BAT dataset from RWTH Aachen into Delta tables exactly as received, so nothing is lost before cleaning.
# MAGIC Every value stays as text, every row keeps the file it came from, and the original column headers (with their units) are kept in `bronze_columns`.
# MAGIC
# MAGIC **Source:** [M5BAT field test dataset, RWTH Aachen](https://publications.rwth-aachen.de/record/1015732), published with
# MAGIC M. Celi Cortés et al., *Applied Energy* 407 (2026) 127340. Check the licence on the record page before publishing anything made from it.
# MAGIC
# MAGIC **Steps**
# MAGIC 1. Run the setup cell. It creates the `m5bat` schema and a `raw` volume for the files.
# MAGIC 2. Download every file from the dataset page and upload them to the volume: **Catalog → workspace → m5bat → Volumes → raw → Upload to this volume**.
# MAGIC    Zip and tar files are fine; the next cell unpacks them.
# MAGIC 3. Run the rest. The inventory and the summary at the end show what the files hold. Then run `02_m5bat_silver`.
# MAGIC
# MAGIC Running it again is safe: archives are only unpacked once, and the bronze tables are rebuilt from the files.

# COMMAND ----------

CATALOG = "workspace"  # Free Edition's default catalog; change it if yours differs
SCHEMA = "m5bat"
VOLUME = "raw"

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {CATALOG}.{SCHEMA}")
spark.sql(f"CREATE VOLUME IF NOT EXISTS {CATALOG}.{SCHEMA}.{VOLUME}")
RAW = f"/Volumes/{CATALOG}/{SCHEMA}/{VOLUME}"


def table(name):
    return f"{CATALOG}.{SCHEMA}.{name}"


print("Upload the dataset files to:", RAW)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Unpack archives
# MAGIC Each archive is unpacked into a folder of the same name beside it, only once. Only regular files are written.

# COMMAND ----------

import gzip
import os
import shutil
import tarfile
import zipfile


def _safe_path(dest, name):
    """Where an archive member goes, refusing anything that would land outside dest."""
    path = os.path.normpath(os.path.join(dest, name))
    if not path.startswith(os.path.normpath(dest) + os.sep):
        raise ValueError(f"unsafe path in archive: {name}")
    return path


def _write_member(stream, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as out:
        shutil.copyfileobj(stream, out, 16 * 1024 * 1024)


def _archive_dest(path):
    lower = path.lower()
    for suffix in (".tar.gz", ".tgz", ".tar", ".zip"):
        if lower.endswith(suffix):
            return path[: -len(suffix)]
    return None


def _raise(err):
    raise err  # os.walk hides errors by default, which would make an unreadable volume look empty


def unpack_archives(root):
    count = 0
    for folder, _, names in os.walk(root, onerror=_raise):
        for name in sorted(names):
            src = os.path.join(folder, name)
            dest = _archive_dest(src)
            if dest is None:
                continue
            if os.path.isdir(dest):
                print("already unpacked:", os.path.relpath(src, root))
                continue
            if src.lower().endswith(".zip"):
                with zipfile.ZipFile(src) as archive:
                    for info in archive.infolist():
                        if info.is_dir() or info.filename.startswith("__MACOSX/"):
                            continue
                        with archive.open(info) as stream:
                            _write_member(stream, _safe_path(dest, info.filename))
            else:
                with tarfile.open(src) as archive:
                    for member in archive:
                        if member.isfile():
                            _write_member(archive.extractfile(member), _safe_path(dest, member.name))
            count += 1
            print("unpacked:", os.path.relpath(src, root), "->", os.path.relpath(dest, root))
    if count == 0:
        print("No new archives to unpack.")


unpack_archives(RAW)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Inventory
# MAGIC Every file in the volume, then the first lines of each one. Archives themselves are listed but not loaded.

# COMMAND ----------

from collections import defaultdict

TEXT_EXT = {".csv", ".txt", ".tsv", ".dat"}
ARCHIVE_EXT = {".zip", ".tar", ".tar.gz"}


def file_ext(name):
    """'.csv', or '.csv.gz' for a gzipped CSV, or '.tar.gz' for a tarball."""
    lower = name.lower()
    if lower.endswith((".tar.gz", ".tgz")):
        return ".tar.gz"
    if lower.endswith(".gz"):
        return os.path.splitext(lower[:-3])[1] + ".gz"
    return os.path.splitext(lower)[1]


def is_text(ext):
    return ext.removesuffix(".gz") in TEXT_EXT


def open_any(path, encoding=None):
    """Binary when encoding is None, text otherwise; .gz files are decompressed on the fly (Spark does the same)."""
    opener = gzip.open if path.lower().endswith(".gz") else open
    if encoding is None:
        return opener(path, "rb")
    return opener(path, "rt", encoding=encoding, errors="replace")


files = []
for folder, _, names in os.walk(RAW, onerror=_raise):
    for name in sorted(names):
        path = os.path.join(folder, name)
        files.append((os.path.relpath(path, RAW), file_ext(name), round(os.path.getsize(path) / 1e6, 2)))

if not files:
    print(f"Python sees no files in {RAW}.")
    try:
        seen = dbutils.fs.ls(RAW)
        if seen:
            print("But Databricks lists these there, so Python can't read the volume on this compute:")
            for f in seen:
                print(" ", f.path, f.size)
        else:
            print("Databricks lists nothing there either: the files were uploaded somewhere else.",
                  "Open the volume in Catalog Explorer and compare the path shown at the top with the one above.")
    except NameError:
        pass  # not running on Databricks

by_name = defaultdict(list)
for rel, ext, size_mb in files:
    by_name[(os.path.basename(rel), size_mb)].append(rel)
for (name, _), paths in by_name.items():
    if len(paths) > 1:
        print(f"WARNING: {name} is in the volume {len(paths)} times ({', '.join(paths)}); "
              "delete the extra copies or their rows will be loaded twice.")
display(spark.createDataFrame(files, "path string, ext string, size_mb double").orderBy("path"))

# COMMAND ----------


def detect_encoding(path):
    """UTF-8 if the start of the file decodes as UTF-8, otherwise Latin-1 (common in German exports)."""
    with open_any(path) as fh:
        data = fh.read(1024 * 1024)
    cut = data.rfind(b"\n")
    if cut > 0:
        data = data[: cut + 1]
    try:
        data.decode("utf-8")
        return "UTF-8"
    except UnicodeDecodeError:
        return "ISO-8859-1"


def _sample_lines(path, encoding, n=20):
    lines = []
    with open_any(path, encoding) as fh:
        for line in fh:
            line = line.rstrip("\r\n")
            if line.strip():
                lines.append(line)
            if len(lines) >= n:
                break
    return lines


def detect_delimiter(path, encoding):
    """The separator that splits every sampled line the same number of times.
    Semicolon is tried first, because files that use it usually write decimals with a comma."""
    lines = _sample_lines(path, encoding)
    if not lines:
        return ","
    best, best_min = ",", 0
    for delim in (";", "\t", ",", "|"):
        counts = [line.count(delim) for line in lines]
        if min(counts) > 0 and len(set(counts)) == 1:
            return delim
        if min(counts) > best_min:
            best, best_min = delim, min(counts)
    return best


def describe_binary(path):
    """List the variables in an HDF5 or MATLAB file."""
    try:
        import h5py

        with h5py.File(path, "r") as h:
            h.visititems(lambda name, obj: print(" ", name, getattr(obj, "shape", ""), getattr(obj, "dtype", "")))
        return
    except ImportError:
        print("  (h5py isn't installed: run `%pip install h5py` in a cell, then run this again)")
    except OSError:
        pass  # not HDF5, so probably a MATLAB file from before v7.3
    try:
        from scipy.io import whosmat

        for name, shape, kind in whosmat(path):
            print(" ", name, shape, kind)
    except Exception as err:
        print("  (could not read it:", err, ")")


def peek(rel, ext, size_mb, n_lines=6, width=2000):
    path = os.path.join(RAW, rel)
    print(f"=== {rel}  ({size_mb} MB)")
    if is_text(ext):
        encoding = detect_encoding(path)
        with open_any(path, encoding) as fh:
            for _ in range(n_lines):
                line = fh.readline()
                if not line:
                    break
                print(line.rstrip("\r\n")[:width])
        print(f"  [encoding {encoding}, separator {detect_delimiter(path, encoding)!r}]")
    elif ext == ".parquet":
        spark.read.parquet(path).printSchema()
    elif ext in (".mat", ".h5", ".hdf5"):
        describe_binary(path)
    elif ext == ".json":
        with open(path, encoding="utf-8", errors="replace") as fh:
            print(fh.read(1500))
    elif ext in ARCHIVE_EXT:
        print("  (archive: its contents are listed separately)")
    else:
        print("  (not previewed)")
    print()


for rel, ext, size_mb in files:
    peek(rel, ext, size_mb)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Bronze tables
# MAGIC Files with the same header (or, for Parquet, the same schema) go into one table, named after what their file names share.
# MAGIC Columns are renamed to plain `snake_case` so Delta accepts them; the original headers are kept in `bronze_columns`, and every file loaded is listed in `bronze_files`.
# MAGIC HDF5 and MATLAB files are skipped here; if the dataset uses them, they get their own loader once we've seen their layout.

# COMMAND ----------

import csv
import re
from collections import defaultdict

from pyspark.sql import functions as F


def slug(text):
    return re.sub(r"[^0-9a-zA-Z]+", "_", text).strip("_").lower()


def clean_columns(names):
    """Delta-safe, unique column names: 'P_AC [kW]' -> 'p_ac_kw'."""
    seen, out = {}, []
    for name in names:
        base = slug(name) or "col"
        if base[0].isdigit():
            base = "c_" + base
        n = seen.get(base, 0)
        seen[base] = n + 1
        out.append(base if n == 0 else f"{base}_{n + 1}")
    return out


def first_line(path, encoding):
    with open_any(path, encoding) as fh:
        return fh.readline().rstrip("\r\n")


def group_name(paths):
    """What the file names in a group share, around the part that changes:
    'test_1_measurement_data' + 'test_2_measurement_data' -> 'test_measurement_data'."""
    stems = [os.path.basename(p).split(".")[0] for p in paths]
    if len(set(stems)) == 1:
        return slug(stems[0]) or "data"
    prefix = os.path.commonprefix(stems)
    suffix = os.path.commonprefix([s[::-1] for s in stems])[::-1]
    shortest = min(len(s) for s in stems)
    if len(prefix) + len(suffix) > shortest:
        suffix = ""
    name = slug(prefix.rstrip("0123456789_- .") + "_" + suffix.lstrip("0123456789_- ."))
    return name if len(name) >= 3 else slug(stems[0]) or "data"


# Group the files: same format, encoding, separator and header -> same table.
groups = defaultdict(list)
for rel, ext, _ in files:
    path = os.path.join(RAW, rel)
    if is_text(ext):
        encoding = detect_encoding(path)
        delim = detect_delimiter(path, encoding)
        groups[("csv", encoding, delim, first_line(path, encoding))].append(path)
    elif ext == ".parquet":
        groups[("parquet", spark.read.parquet(path).schema.simpleString())].append(path)
    elif ext in (".mat", ".h5", ".hdf5"):
        print("skipped for now (binary):", rel)

loaded, column_rows, file_rows, used = {}, [], [], set()
for key, paths in sorted(groups.items(), key=lambda kv: kv[1][0]):
    name = "bronze_" + group_name(paths)
    while name in used:
        name += "_x"
    used.add(name)

    if key[0] == "csv":
        _, encoding, delim, _ = key
        df = (
            spark.read.option("header", True)
            .option("sep", delim)
            .option("encoding", encoding)
            .option("inferSchema", False)  # bronze keeps every value as text
            .csv(paths)
        )
    else:
        encoding, delim = None, None
        df = spark.read.parquet(*paths)

    originals = df.columns
    if key[0] == "csv":
        # Keep the header exactly as written (Spark renames repeated headers like 'SOC [%]' to 'SOC [%]4').
        header = next(csv.reader([key[3]], delimiter=delim))
        header[0] = header[0].lstrip("\ufeff")
        if len(header) == len(originals):
            originals = header
    cleaned = clean_columns(originals)
    df = df.select("*", F.col("_metadata.file_path").alias("_source_file")).toDF(*cleaned, "_source_file")
    df = df.withColumn("_ingested_at", F.current_timestamp())
    df.write.mode("overwrite").option("overwriteSchema", True).saveAsTable(table(name))

    loaded[name] = paths
    column_rows += [(name, i, o, c) for i, (o, c) in enumerate(zip(originals, cleaned))]
    file_rows += [(os.path.relpath(p, RAW), name, key[0], encoding, delim) for p in paths]
    print(f"{name}: {len(paths)} file(s), {len(cleaned)} columns")

if loaded:
    (
        spark.createDataFrame(column_rows, "table string, position int, original string, column string")
        .write.mode("overwrite").option("overwriteSchema", True).saveAsTable(table("bronze_columns"))
    )
    (
        spark.createDataFrame(file_rows, "path string, table string, format string, encoding string, separator string")
        .write.mode("overwrite").option("overwriteSchema", True).saveAsTable(table("bronze_files"))
    )
else:
    print("Nothing loaded: no CSV, text or Parquet files found.")

# Bronze tables left over from an earlier run (e.g. files since renamed or removed) would confuse later steps.
keep = set(loaded) | {"bronze_columns", "bronze_files"}
for row in spark.sql(f"SHOW TABLES IN {CATALOG}.{SCHEMA}").collect():
    if row.tableName.startswith("bronze_") and row.tableName not in keep:
        spark.sql(f"DROP TABLE {table(row.tableName)}")
        print("dropped old table:", row.tableName)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Summary
# MAGIC What each bronze table holds. Next: `02_m5bat_silver`.

# COMMAND ----------

for name, paths in loaded.items():
    t = spark.table(table(name))
    first = t.columns[0]
    row = t.agg(F.count("*").alias("rows"), F.min(first).alias("lo"), F.max(first).alias("hi")).first()
    print(f"{name}: {row['rows']:,} rows, {len(t.columns) - 2} data columns, {len(paths)} file(s)")
    print(f"  first column '{first}' runs from {row['lo']} to {row['hi']}")
    print("  columns:", ", ".join(t.columns[:-2]))
    print()
