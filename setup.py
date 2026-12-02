from setuptools import setup, find_packages

setup(
    name='helmet_utils',
    version='0.5.0',
    description='Utilities for the processing and adjusting of data used by Helmet',
    author='Santeri Hiitola | HSL',
    license='EUPL',
    python_requires='>=3.10',
    packages=find_packages(),
    package_data={
        'helmet_utils': ['data/elevation_fixes.csv', 'data/landcover.tif', 'data/SIJ2023_aluejako.gpkg'],
    },
    zip_safe=False,
    install_requires=[
        'geopandas>=1.0',
        'numpy',
        'pandas',
        'shapely>=2.0',
        'pyproj',
        'tqdm',
        'tabulate',
        'httpx',
        'rasterio',
        'rasterstats',
        'rtree',
        'requests',
    ],
    extras_require={
        'lam': ['matplotlib'],
        'prediction': ['matplotlib', 'scikit-learn'],
    },
)
