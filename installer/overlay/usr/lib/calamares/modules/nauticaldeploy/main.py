import sys
import libcalamares

sys.path.insert(0, "/usr/lib/nautical-installer")
import jobs


def pretty_name():
    return "Install Nautical and the selected local AI profile"


def run():
    return jobs.run("deploy", libcalamares)
