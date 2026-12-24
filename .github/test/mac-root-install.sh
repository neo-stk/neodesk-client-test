#!/bin/sh
# An "installer" for the fleet task of mac_root.py: says who runs it, and
# leaves the proof where only root writes.
echo "uid $(id -u)"
id -u > /var/root/nd-e2e-root-task.txt
