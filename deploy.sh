#!/bin/bash
git add .
git commit -m "${1:-AI generated automatic updates}"
git push origin main
ssh kiyopoi "cd /path/folder/server && git pull origin main"