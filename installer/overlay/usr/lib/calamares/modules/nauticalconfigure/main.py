import sys
import libcalamares

sys.path.insert(0, "/usr/lib/nautical-installer")
import jobs


def pretty_name():
    return "Prepare both kernels, GRUB and the first system snapshot"


def run():
    return jobs.run("configure", libcalamares)
