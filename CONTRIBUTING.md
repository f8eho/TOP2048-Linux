# Reporting a test

Open a report with the package version, Linux distribution, programmer model,
exact chip marking, package, adapter, profile, voltage, operation and outcome.
Distinguish simulation, empty ZIF and live chip. Do not upload firmware,
calibration data, SQLite databases or vendor assets. Check logs for private paths.

Run the standalone tests with `python3 -m unittest discover -s tests`.
Build a Debian package with `packaging/build-deb.sh`.
