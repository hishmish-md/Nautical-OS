import sys
import libcalamares

sys.path.insert(0, "/usr/lib/nautical-installer")
import jobs


def pretty_name():
    return "Verify the offline installation files"


def run():
    return jobs.run("verify", libcalamares)
