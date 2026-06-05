#!/bin/bash

# DigiKey Production API Credentials
export DIGIKEY_CLIENT_ID=$(< .digikey_client_id)
export DIGIKEY_CLIENT_SECRET=$(< .digikey_client_secret)


# Create a shorter alias for the component-cache tool
alias cc="component-cache"

# Activate the python virtual environment
if [ -f ".venv/bin/activate" ]; then
    source .venv/bin/activate
else
    echo "Warning: .venv/bin/activate not found. Virtual environment not activated."
fi

echo "Component Cache environment configured!"
echo " - Virtual environment activated."
echo " - DigiKey API credentials loaded."
echo " - Alias 'cc' created. You can now type 'cc list' instead of 'component-cache list'."
