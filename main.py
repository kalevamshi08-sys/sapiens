from flask import Flask, render_template, request, jsonify
import requests
import time
import re
from urllib.parse import quote
from typing import List, Dict, Tuple, Optional

app = Flask(__name__)

class AdvancedGeocoder:
    """Ultra-advanced geocoding with smart fallbacks and multiple strategies"""

    def __init__(self):
        self.results = []
        self.seen_coords = set()
        self.search_log = []

    def _is_duplicate(self, lat: float, lon: float, threshold: float = 0.0001) -> bool:
        """Check if coordinates are duplicate with tighter threshold"""
        for seen_lat, seen_lon in self.seen_coords:
            if abs(lat - seen_lat) < threshold and abs(lon - seen_lon) < threshold:
                return True
        return False

    def _add_result(self, lat: float, lon: float, display_name: str, 
                   type_label: str, source: str, **extra) -> bool:
        """Add non-duplicate result"""
        if not self._is_duplicate(lat, lon):
            result = {
                'lat': lat,
                'lon': lon,
                'display_name': display_name,
                'type': type_label,
                'source': source,
                'importance': extra.get('importance', 0.5),
                **extra
            }
            self.results.append(result)
            self.seen_coords.add((lat, lon))
            return True
        return False

    def _log(self, message: str):
        """Log search progress"""
        print(f"  {message}")
        self.search_log.append(message)

    def _generate_search_variations(self, address: str) -> List[str]:
        """Generate smart search variations"""
        variations = [address]

        # Add without punctuation
        no_punct = re.sub(r'[,.\-;:]', ' ', address)
        variations.append(no_punct)

        # Add with different spacing
        normalized = re.sub(r'\s+', ' ', address)
        variations.append(normalized)

        # If contains digits, try separating them
        if re.search(r'\d', address):
            with_space = re.sub(r'(\d+)([A-Za-z])', r'\1 \2', address)
            variations.append(with_space)

        # Remove duplicates while preserving order
        seen = set()
        unique_variations = []
        for v in variations:
            v_clean = v.strip()
            if v_clean and v_clean not in seen:
                seen.add(v_clean)
                unique_variations.append(v_clean)

        return unique_variations

    def _search_nominatim(self, search_term: str) -> int:
        """Search using Nominatim with multiple strategies"""
        self._log(f"→ Nominatim: '{search_term}'")
        found = 0

        base_url = "https://nominatim.openstreetmap.org/search"
        headers = {
            'User-Agent': 'AdvancedMapSearch/6.0',
            'Accept-Language': 'en-US,en;q=0.9'
        }

        # Strategy 1: High detail search
        try:
            params = {
                'q': search_term,
                'format': 'json',
                'limit': 50,
                'addressdetails': 1,
                'extratags': 1,
                'namedetails': 1,
                'dedupe': 0
            }

            response = requests.get(base_url, params=params, headers=headers, timeout=15)

            if response.status_code == 200:
                data = response.json()

                for item in data:
                    lat, lon = float(item['lat']), float(item['lon'])

                    # Build comprehensive type
                    item_class = item.get('class', '')
                    item_type = item.get('type', '')
                    extratags = item.get('extratags', {})
                    address = item.get('address', {})

                    type_label = (
                        extratags.get('amenity') or
                        address.get('amenity') or
                        item_type or
                        item_class or
                        'Place'
                    ).replace('_', ' ').title()

                    importance = float(item.get('importance', 0.5))

                    # Boost specific types
                    if any(key in extratags for key in ['amenity', 'building', 'shop']):
                        importance += 0.25

                    if self._add_result(
                        lat, lon,
                        item['display_name'],
                        type_label,
                        'Nominatim',
                        importance=importance,
                        osm_type=item.get('osm_type'),
                        osm_id=item.get('osm_id'),
                        place_rank=item.get('place_rank', 30)
                    ):
                        found += 1

                time.sleep(1)
        except Exception as e:
            self._log(f"  ⚠️ Nominatim error: {str(e)[:50]}")

        return found

    def _search_overpass(self, search_term: str) -> int:
        """Search using Overpass API - direct OSM database"""
        self._log(f"→ Overpass: '{search_term}'")
        found = 0

        # Escape for regex
        escaped = search_term.replace('"', '\\"')

        # Multiple targeted queries
        queries = [
            # Query 1: By name in nodes and ways
            f'''
            [out:json][timeout:25];
            (
              node[name~"{escaped}",i];
              way[name~"{escaped}",i];
              node["addr:full"~"{escaped}",i];
              way["addr:full"~"{escaped}",i];
            );
            out center 50;
            ''',

            # Query 2: Amenities with matching name
            f'''
            [out:json][timeout:25];
            (
              node[amenity][name~"{escaped}",i];
              way[amenity][name~"{escaped}",i];
              node[shop][name~"{escaped}",i];
              way[shop][name~"{escaped}",i];
              node[tourism][name~"{escaped}",i];
            );
            out center 50;
            ''',

            # Query 3: Address components
            f'''
            [out:json][timeout:25];
            (
              node["addr:street"~"{escaped}",i];
              way["addr:street"~"{escaped}",i];
              node["addr:place"~"{escaped}",i];
            );
            out center 30;
            '''
        ]

        overpass_url = "https://overpass-api.de/api/interpreter"

        for query in queries:
            if found >= 30:
                break

            try:
                response = requests.post(
                    overpass_url,
                    data={'data': query},
                    timeout=30
                )

                if response.status_code == 200:
                    data = response.json()

                    for element in data.get('elements', []):
                        # Get coordinates
                        if element['type'] == 'node':
                            lat, lon = element['lat'], element['lon']
                        elif 'center' in element:
                            lat, lon = element['center']['lat'], element['center']['lon']
                        else:
                            continue

                        tags = element.get('tags', {})

                        # Build name
                        name = (
                            tags.get('name') or
                            tags.get('official_name') or
                            tags.get('alt_name') or
                            tags.get('addr:housename') or
                            'Unnamed'
                        )

                        # Build full address
                        addr_parts = [name]

                        street_parts = []
                        if tags.get('addr:housenumber'):
                            street_parts.append(tags['addr:housenumber'])
                        if tags.get('addr:street'):
                            street_parts.append(tags['addr:street'])

                        if street_parts:
                            addr_parts.append(' '.join(street_parts))

                        for key in ['addr:city', 'addr:state', 'addr:country']:
                            if tags.get(key):
                                addr_parts.append(tags[key])

                        display_name = ', '.join(filter(None, addr_parts))

                        # Determine type
                        type_label = (
                            tags.get('amenity') or
                            tags.get('shop') or
                            tags.get('tourism') or
                            tags.get('building') or
                            tags.get('place') or
                            'Location'
                        ).replace('_', ' ').title()

                        if self._add_result(
                            lat, lon,
                            display_name,
                            type_label,
                            'Overpass',
                            importance=0.85,
                            amenity=tags.get('amenity', ''),
                            osm_type=element['type'],
                            osm_id=element.get('id')
                        ):
                            found += 1

                time.sleep(1)

            except Exception as e:
                self._log(f"  ⚠️ Overpass query error: {str(e)[:50]}")

        return found

    def _search_photon(self, search_term: str) -> int:
        """Search using Photon geocoder"""
        self._log(f"→ Photon: '{search_term}'")
        found = 0

        try:
            url = "https://photon.komoot.io/api/"
            params = {
                'q': search_term,
                'limit': 30,
                'lang': 'en'
            }

            response = requests.get(url, params=params, timeout=12)

            if response.status_code == 200:
                data = response.json()

                for feature in data.get('features', []):
                    coords = feature['geometry']['coordinates']
                    lat, lon = coords[1], coords[0]

                    props = feature['properties']

                    # Build display name
                    parts = []
                    for key in ['name', 'street', 'housenumber', 'city', 'state', 'country']:
                        if props.get(key):
                            parts.append(str(props[key]))

                    display_name = ', '.join(parts) if parts else 'Location'

                    type_label = (
                        props.get('osm_value') or
                        props.get('type') or
                        'Place'
                    ).replace('_', ' ').title()

                    if self._add_result(
                        lat, lon,
                        display_name,
                        type_label,
                        'Photon',
                        importance=0.7,
                        osm_key=props.get('osm_key')
                    ):
                        found += 1

            time.sleep(0.5)

        except Exception as e:
            self._log(f"  ⚠️ Photon error: {str(e)[:50]}")

        return found

    def geocode(self, address: str) -> List[Dict]:
        """Main geocoding method with comprehensive search"""
        self.results = []
        self.seen_coords = set()
        self.search_log = []

        print(f"\n{'='*70}")
        print(f"🔍 SEARCHING: '{address}'")
        print(f"{'='*70}")

        # Generate search variations
        variations = self._generate_search_variations(address)
        self._log(f"Generated {len(variations)} search variations")

        total_found = 0

        # Search with each variation
        for i, variation in enumerate(variations[:3], 1):  # Limit to 3 variations
            self._log(f"\n--- Variation {i}: '{variation}' ---")

            # Try Overpass first (most accurate for specific places)
            found = self._search_overpass(variation)
            total_found += found

            if total_found >= 20:
                break

            # Try Nominatim
            found = self._search_nominatim(variation)
            total_found += found

            if total_found >= 30:
                break

            # Try Photon
            found = self._search_photon(variation)
            total_found += found

            if total_found >= 40:
                break

        # Sort results by importance
        self.results.sort(key=lambda x: x['importance'], reverse=True)

        # Remove near-duplicates by name
        unique_results = []
        seen_names = set()

        for result in self.results:
            # Create a normalized name key
            name_key = result['display_name'][:80].lower().strip()
            name_key = re.sub(r'\s+', ' ', name_key)

            if name_key not in seen_names:
                seen_names.add(name_key)
                unique_results.append(result)

        print(f"\n{'='*70}")
        print(f"✅ FOUND {len(unique_results)} unique locations")
        print(f"{'='*70}\n")

        return unique_results[:100]  # Return up to 100 best results

# Global geocoder instance
geocoder = AdvancedGeocoder()

def get_route(start_coords, end_coords):
    """Get route using OSRM"""
    url = f"http://router.project-osrm.org/route/v1/driving/{start_coords[1]},{start_coords[0]};{end_coords[1]},{end_coords[0]}"
    params = {
        'overview': 'full',
        'geometries': 'geojson',
        'steps': 'true'
    }

    try:
        response = requests.get(url, params=params, timeout=15)

        if response.status_code == 200:
            data = response.json()

            if data.get('code') == 'Ok':
                route = data['routes'][0]
                return {
                    'coordinates': route['geometry']['coordinates'],
                    'distance': route['distance'],
                    'duration': route['duration']
                }
    except Exception as e:
        print(f"Routing error: {e}")

    return None

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/search_place', methods=['POST'])
def search_place():
    address = request.json.get('address', '').strip()

    if not address or len(address) < 2:
        return jsonify({
            'success': False,
            'message': 'Please enter at least 2 characters'
        })

    results = geocoder.geocode(address)

    if results:
        return jsonify({
            'success': True,
            'data': results,
            'search_log': geocoder.search_log
        })

    return jsonify({
        'success': False,
        'message': 'No results found. Try being more specific (e.g., add city name).'
    })

@app.route('/get_route', methods=['POST'])
def get_route_endpoint():
    start_address = request.json.get('start')
    end_address = request.json.get('end')

    start_results = geocoder.geocode(start_address)
    end_results = geocoder.geocode(end_address)

    if not start_results or not end_results:
        return jsonify({'success': False, 'message': 'Could not find one or both locations'})

    start_location = start_results[0]
    end_location = end_results[0]

    start_coords = [start_location['lat'], start_location['lon']]
    end_coords = [end_location['lat'], end_location['lon']]

    route = get_route(start_coords, end_coords)

    if route:
        return jsonify({
            'success': True,
            'data': {
                'start': start_location,
                'end': end_location,
                'route': route['coordinates'],
                'distance_km': round(route['distance'] / 1000, 2),
                'duration_min': round(route['duration'] / 60, 2)
            }
        })

    return jsonify({'success': False, 'message': 'Could not calculate route'})

if __name__ == '__main__':
    print("\n" + "="*70)
    print("🌍 ADVANCED MAP SEARCH - FIND ANY PLACE ON EARTH")
    print("="*70)
    print("✨ Features:")
    print("   • Multi-API search (Nominatim, Overpass, Photon)")
    print("   • Direct OSM database queries")
    print("   • Smart search variations")
    print("   • Finds hospitals, restaurants, ANY address")
    print("   • Works for villages, streets, buildings")
    print("   • Global coverage - all countries")
    print("="*70 + "\n")
    app.run(host='0.0.0.0', port=5000, debug=True)