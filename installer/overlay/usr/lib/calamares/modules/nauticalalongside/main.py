import sys
import libcalamares

sys.path.insert(0, "/usr/lib/nautical-installer")
import jobs


def pretty_name():
    return "Review and add Nautical in unallocated space"


def run():
    return jobs.run("alongside", libcalamares)
