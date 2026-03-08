# src/sync_trails.py
import requests
import os
from datetime import datetime
from dotenv import load_dotenv
import json
import time
import overpy  # OpenStreetMap client

load_dotenv()

WEATHER_API_KEY = os.getenv('WEATHER_API_KEY')
NPS_API_KEY = os.getenv('NPS_API_KEY')


class TrailSync:
    def __init__(self):
        self.weather_base_url = "https://api.openweathermap.org/data/2.5"
        self.nps_base_url = "https://developer.nps.gov/api/v1"
        self.osm_api = overpy.Overpass()
        self.trails = []

    def fetch_weather(self, lat, lon):
        """Fetch current weather conditions"""
        print(f"📡 Fetching weather for ({lat}, {lon})...")

        url = f"{self.weather_base_url}/weather"
        params = {
            "lat": lat,
            "lon": lon,
            "appid": WEATHER_API_KEY,
            "units": "imperial"
        }

        try:
            response = requests.get(url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()

            print(f"✓ Weather: {data['weather'][0]['description']}, {data['main']['temp']}°F")
            return data

        except requests.exceptions.RequestException as e:
            print(f"❌ Weather API error: {e}")
            return None

    def fetch_nps_parks(self, state_code="WA", limit=10):
        """Fetch National Parks from NPS API"""
        print(f"📡 Fetching National Parks in {state_code}...")

        url = f"{self.nps_base_url}/parks"
        params = {
            "stateCode": state_code,
            "api_key": NPS_API_KEY,
            "limit": limit
        }

        try:
            response = requests.get(url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()

            parks = data.get('data', [])
            print(f"✓ Found {len(parks)} parks")
            return parks

        except requests.exceptions.RequestException as e:
            print(f"❌ NPS API error: {e}")
            return []

    def fetch_osm_trails(self, lat, lon, radius_km=50):
        """
        Fetch hiking trails from OpenStreetMap
        This uses Overpass API - no authentication needed!
        """
        print(f"📡 Fetching trails from OpenStreetMap (radius: {radius_km}km)...")

        try:
            # Overpass QL query for hiking routes
            # This finds ways/relations tagged as hiking routes
            query = f"""
            [out:json];
            (
              way["highway"="path"]["sac_scale"](around:{radius_km * 1000},{lat},{lon});
              way["highway"="footway"]["name"](around:{radius_km * 1000},{lat},{lon});
              relation["route"="hiking"](around:{radius_km * 1000},{lat},{lon});
            );
            out body;
            >;
            out skel qt;
            """

            result = self.osm_api.query(query)

            trails = []

            # Process ways (paths)
            for way in result.ways:
                if way.tags.get('name'):  # Only include named trails
                    trails.append({
                        'type': 'way',
                        'id': way.id,
                        'name': way.tags.get('name', 'Unnamed Trail'),
                        'surface': way.tags.get('surface', 'Unknown'),
                        'difficulty': way.tags.get('sac_scale', 'Unknown'),
                        'description': way.tags.get('description', ''),
                        'source': 'OpenStreetMap'
                    })

            # Process relations (multi-segment routes)
            for relation in result.relations:
                if relation.tags.get('name'):
                    trails.append({
                        'type': 'relation',
                        'id': relation.id,
                        'name': relation.tags.get('name', 'Unnamed Route'),
                        'distance': relation.tags.get('distance', 'Unknown'),
                        'difficulty': relation.tags.get('osmc:symbol', 'Unknown'),
                        'description': relation.tags.get('description', ''),
                        'source': 'OpenStreetMap'
                    })

            print(f"✓ Found {len(trails)} trails from OSM")
            return trails

        except Exception as e:
            print(f"❌ OSM API error: {e}")
            return []

    def normalize_nps_park(self, park, weather):
        """Normalize NPS park data"""
        return {
            "id": f"nps_{park.get('parkCode')}",
            "name": park.get('fullName'),
            "location": f"{park.get('states')}, USA",
            "summary": park.get('description', '')[:500],  # Limit length
            "difficulty": "varies",  # Parks have multiple trails
            "rating": 4.5,  # NPS parks are generally highly rated
            "activities": [a.get('name') for a in park.get('activities', [])[:5]],
            "park_url": park.get('url'),
            "img_url": park.get('images', [{}])[0].get('url') if park.get('images') else None,

            "conditions": {
                "weather": weather.get("weather", [{}])[0].get("description") if weather else "Unknown",
                "temperature": weather.get("main", {}).get("temp") if weather else None,
                "alerts": park.get('weatherInfo', ''),
                "last_updated": datetime.now().isoformat()
            },

            "indexed_at": datetime.now().isoformat(),
            "data_source": "nps"
        }

    def normalize_osm_trail(self, trail, weather):
        """Normalize OSM trail data"""
        # Map SAC scale to difficulty
        difficulty_map = {
            'hiking': 'easy',
            'mountain_hiking': 'moderate',
            'demanding_mountain_hiking': 'hard',
            'alpine_hiking': 'very_hard',
            'demanding_alpine_hiking': 'expert',
            'difficult_alpine_hiking': 'expert'
        }

        sac_scale = trail.get('difficulty', 'Unknown')
        difficulty = difficulty_map.get(sac_scale, 'unknown')

        return {
            "id": f"osm_{trail['type']}_{trail['id']}",
            "name": trail.get('name'),
            "location": "OpenStreetMap",  # OSM doesn't have structured location data
            "summary": trail.get('description', 'Trail data from OpenStreetMap'),
            "difficulty": difficulty,
            "rating": 3.5,  # Default - OSM doesn't have ratings
            "surface": trail.get('surface', 'Unknown'),
            "trail_url": f"https://www.openstreetmap.org/{trail['type']}/{trail['id']}",

            "conditions": {
                "weather": weather.get("weather", [{}])[0].get("description") if weather else "Unknown",
                "temperature": weather.get("main", {}).get("temp") if weather else None,
                "last_updated": datetime.now().isoformat()
            },

            "indexed_at": datetime.now().isoformat(),
            "data_source": "openstreetmap"
        }

    def sync(self, lat, lon, state_code="WA", radius_km=30):
        """
        Main sync function - fetches from multiple sources
        This mimics Glean's multi-connector approach
        """
        print("\n" + "=" * 60)
        print("🔄 STARTING TRAIL SYNC (Multi-Source)")
        print("=" * 60 + "\n")

        start_time = time.time()
        all_trails = []

        # Fetch weather once for the area
        weather = self.fetch_weather(lat, lon)

        # Source 1: National Parks
        print("\n--- Source 1: National Park Service ---")
        nps_parks = self.fetch_nps_parks(state_code)
        for park in nps_parks:
            normalized = self.normalize_nps_park(park, weather)
            all_trails.append(normalized)
            print(f"  ✓ Indexed: {park['fullName']}")

        # Source 2: OpenStreetMap trails
        print("\n--- Source 2: OpenStreetMap ---")
        osm_trails = self.fetch_osm_trails(lat, lon, radius_km)
        for trail in osm_trails[:20]:  # Limit to 20 to avoid overwhelming
            normalized = self.normalize_osm_trail(trail, weather)
            all_trails.append(normalized)
            print(f"  ✓ Indexed: {trail['name']}")

        self.trails = all_trails

        # Calculate metrics
        duration = time.time() - start_time
        crawl_rate = len(all_trails) / duration if duration > 0 else 0

        print("\n" + "=" * 60)
        print("✅ SYNC COMPLETE")
        print("=" * 60)
        print(f"Total trails indexed: {len(all_trails)}")
        print(f"  - NPS Parks: {len(nps_parks)}")
        print(f"  - OSM Trails: {len(osm_trails[:20])}")
        print(f"Duration: {duration:.2f} seconds")
        print(f"Crawl rate: {crawl_rate:.2f} trails/second")
        print("=" * 60 + "\n")

        return all_trails

    def save_to_file(self, filename="data/trails_data.json"):
        """Save indexed data to file"""
        os.makedirs(os.path.dirname(filename), exist_ok=True)
        with open(filename, 'w') as f:
            json.dump(self.trails, f, indent=2)
        print(f"💾 Saved {len(self.trails)} trails to {filename}")


if __name__ == "__main__":
    # Seattle coordinates
    SEATTLE_LAT = 47.6062
    SEATTLE_LON = -122.3321

    syncer = TrailSync()

    # Run sync
    trails = syncer.sync(SEATTLE_LAT, SEATTLE_LON, state_code="WA", radius_km=50)

    # Save results
    syncer.save_to_file("data/trails_data.json")

    # Print samples from each source
    if trails:
        print("\n📊 Sample NPS park:")
        nps_sample = next((t for t in trails if t['data_source'] == 'nps'), None)
        if nps_sample:
            print(json.dumps(nps_sample, indent=2))

        print("\n📊 Sample OSM trail:")
        osm_sample = next((t for t in trails if t['data_source'] == 'openstreetmap'), None)
        if osm_sample:
            print(json.dumps(osm_sample, indent=2))