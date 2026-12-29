"""How many of the demo lab's VMs a period holds that are off, of a host, of a size (demo_dryrun.made): a count written down is right on one day only."""
import demo_dryrun as D


def made(period, off=None, host="", mem=0, cpu=0):
    at = {h["name"].split(".")[0]: h["moid"] for h in D.HOSTS}
    return len(D.made(period, lambda v: (off is None or (v["power"] == "POWERED_OFF") == off) and (not host or v["host"] == at[host]) and v["mem_mib"] >= mem * 1024 and v["cpu"] >= cpu))


FULL = D.longer_year()
